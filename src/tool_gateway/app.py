"""FastAPI application for the deterministic tool gateway."""

import time
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from tool_gateway.audit import AuditLogger, redact_value
from tool_gateway.idempotency import (
    IdempotencyConflictError,
    IdempotencyStore,
    compute_payload_hash,
)
from tool_gateway.registry import (
    ToolGatewayError,
    ToolNotFoundError,
    ToolPermissionError,
    ToolRegistry,
    ToolValidationError,
    build_default_registry,
)
from tool_gateway.retry import execute_with_retry
from tool_gateway.schemas import ToolCallRequest, ToolCallResponse


def _status_code_for_error(exc: ToolGatewayError) -> int:
    if isinstance(exc, ToolNotFoundError):
        return 404
    if isinstance(exc, ToolPermissionError):
        return 403
    if isinstance(exc, ToolValidationError):
        return 422
    if isinstance(exc, IdempotencyConflictError):
        return 409
    return 500


def create_app(
    *,
    registry: ToolRegistry | None = None,
    idempotency_store: IdempotencyStore | None = None,
    audit_logger: AuditLogger | None = None,
) -> FastAPI:
    """Create and configure the FastAPI deterministic tool gateway."""
    app = FastAPI(
        title="Deterministic Tool Gateway",
        version="0.1.0",
        description="Enforces strict validation, allowlists, idempotency, retries, and redacted audit logging.",
    )

    app.state.registry = registry or build_default_registry()
    app.state.idempotency_store = idempotency_store or IdempotencyStore()
    app.state.audit_logger = audit_logger or AuditLogger()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/tools")
    def list_tools() -> dict[str, list[dict[str, Any]]]:
        tools = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_model.model_json_schema(),
                "allowed_callers": sorted(tool.allowed_callers),
                "max_retries": tool.max_retries,
                "timeout_seconds": tool.timeout_seconds,
            }
            for tool in app.state.registry.list_tools()
        ]
        return {"tools": tools}

    @app.post("/tools/invoke", response_model=ToolCallResponse)
    def invoke_tool(request: ToolCallRequest) -> JSONResponse:
        start = time.perf_counter()
        payload_hash = compute_payload_hash(request.tool_name, request.arguments)

        try:
            # 1. Authorize caller & validate arguments before touching idempotency or execution
            definition = app.state.registry.authorize(request.tool_name, request.caller_id)
            app.state.registry.validate_arguments(definition, request.arguments)

            # 2. Check idempotency store for replay or conflict
            replayed = app.state.idempotency_store.get(
                request.caller_id,
                request.idempotency_key,
                payload_hash,
            )
            if replayed is not None:
                latency_ms = (time.perf_counter() - start) * 1000.0
                replayed_resp = replayed.model_copy(
                    update={"latency_ms": round(latency_ms, 3), "trace_id": request.trace_id}
                )
                app.state.audit_logger.log_event(
                    trace_id=request.trace_id,
                    caller_id=request.caller_id,
                    tool_name=request.tool_name,
                    status=replayed_resp.status,
                    latency_ms=replayed_resp.latency_ms,
                    arguments=request.arguments,
                )
                return JSONResponse(status_code=200, content=replayed_resp.model_dump())

            # 3. Execute with bounded retries and timeout
            result = execute_with_retry(
                lambda: app.state.registry.execute(
                    request.tool_name,
                    request.caller_id,
                    request.arguments,
                ),
                tool_name=definition.name,
                max_retries=definition.max_retries,
                timeout_seconds=definition.timeout_seconds,
            )

            latency_ms = (time.perf_counter() - start) * 1000.0
            response = ToolCallResponse(
                status="ok",
                result=result,
                latency_ms=round(latency_ms, 3),
                trace_id=request.trace_id,
            )
            app.state.idempotency_store.put(
                request.caller_id,
                request.idempotency_key,
                payload_hash,
                response,
            )
            app.state.audit_logger.log_event(
                trace_id=request.trace_id,
                caller_id=request.caller_id,
                tool_name=request.tool_name,
                status=response.status,
                latency_ms=response.latency_ms,
                arguments=request.arguments,
            )
            return JSONResponse(status_code=200, content=response.model_dump())

        except ToolGatewayError as exc:
            latency_ms = (time.perf_counter() - start) * 1000.0
            status = (
                "rejected"
                if isinstance(
                    exc,
                    (
                        ToolNotFoundError,
                        ToolPermissionError,
                        ToolValidationError,
                        IdempotencyConflictError,
                    ),
                )
                else "error"
            )
            safe_error_message = redact_value(exc.message)
            response = ToolCallResponse(
                status=status,
                error_code=exc.code,
                error_message=safe_error_message,
                retryable=exc.retryable,
                latency_ms=round(latency_ms, 3),
                trace_id=request.trace_id,
            )
            app.state.audit_logger.log_event(
                trace_id=request.trace_id,
                caller_id=request.caller_id,
                tool_name=request.tool_name,
                status=response.status,
                latency_ms=response.latency_ms,
                arguments=request.arguments,
                error_code=exc.code,
                error_message=exc.message,
            )
            return JSONResponse(
                status_code=_status_code_for_error(exc),
                content=response.model_dump(),
            )

    return app


app = create_app()
