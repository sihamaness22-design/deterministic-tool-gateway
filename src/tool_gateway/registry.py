"""In-memory tool registry with strict allowlist enforcement and Pydantic argument validation."""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tool_gateway.schemas import ToolDefinition

ToolHandler = Callable[[BaseModel], dict[str, Any]]


class ToolGatewayError(Exception):
    """Base exception for deterministic tool gateway errors."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class ToolNotFoundError(ToolGatewayError):
    """Raised when a requested tool is not registered."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(
            code="TOOL_NOT_FOUND",
            message=f"Tool '{tool_name}' is not registered.",
            retryable=False,
        )


class ToolPermissionError(ToolGatewayError):
    """Raised when a caller is not allowlisted for a tool."""

    def __init__(self, caller_id: str, tool_name: str) -> None:
        super().__init__(
            code="CALLER_NOT_ALLOWED",
            message=f"Caller '{caller_id}' is not allowed to invoke '{tool_name}'.",
            retryable=False,
        )


class ToolValidationError(ToolGatewayError):
    """Raised when tool arguments fail Pydantic schema validation."""

    def __init__(self, tool_name: str, details: str) -> None:
        super().__init__(
            code="INVALID_ARGUMENTS",
            message=f"Validation failed for '{tool_name}': {details}",
            retryable=False,
        )


class ToolExecutionError(ToolGatewayError):
    """Raised when a tool handler fails during execution."""

    def __init__(self, tool_name: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(
            code="TOOL_EXECUTION_ERROR",
            message=f"Execution failed for '{tool_name}': {message}",
            retryable=retryable,
        )


class ToolRegistry:
    """In-memory registry enforcing allowlists and strict Pydantic validation."""

    def __init__(self) -> None:
        self._definitions: dict[str, ToolDefinition] = {}
        self._handlers: dict[str, ToolHandler] = {}

    def register(self, definition: ToolDefinition, handler: ToolHandler) -> None:
        """Register a tool definition and its handler."""
        if definition.name in self._definitions:
            raise ValueError(f"Tool '{definition.name}' is already registered.")
        self._definitions[definition.name] = definition
        self._handlers[definition.name] = handler

    def get_definition(self, tool_name: str) -> ToolDefinition:
        """Return the definition for a registered tool or raise ToolNotFoundError."""
        definition = self._definitions.get(tool_name)
        if definition is None:
            raise ToolNotFoundError(tool_name)
        return definition

    def list_tools(self) -> list[ToolDefinition]:
        """Return all registered tool definitions sorted by name."""
        return [self._definitions[name] for name in sorted(self._definitions)]

    def authorize(self, tool_name: str, caller_id: str) -> ToolDefinition:
        """Verify that the tool exists and the caller is explicitly allowlisted."""
        definition = self.get_definition(tool_name)
        if caller_id not in definition.allowed_callers:
            raise ToolPermissionError(caller_id, tool_name)
        return definition

    def validate_arguments(self, definition: ToolDefinition, arguments: dict[str, Any]) -> BaseModel:
        """Validate raw arguments against the tool's Pydantic input model."""
        try:
            return definition.input_model.model_validate(arguments)
        except ValidationError as exc:
            raise ToolValidationError(definition.name, str(exc)) from exc

    def execute(
        self,
        tool_name: str,
        caller_id: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Authorize caller, validate arguments, and execute the registered tool handler."""
        definition = self.authorize(tool_name, caller_id)
        validated_input = self.validate_arguments(definition, arguments)
        handler = self._handlers[tool_name]
        try:
            return handler(validated_input)
        except ToolGatewayError:
            raise
        except Exception as exc:
            raise ToolExecutionError(tool_name, str(exc), retryable=False) from exc


# ---------------------------------------------------------------------------
# Offline-safe demo tools
# ---------------------------------------------------------------------------


class LookupOrderStatusInput(BaseModel):
    """Input schema for lookup_order_status."""

    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(..., min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class CalculateRestockQtyInput(BaseModel):
    """Input schema for calculate_restock_qty."""

    model_config = ConfigDict(extra="forbid")

    sku: str = Field(..., min_length=2, max_length=64)
    current_stock: int = Field(..., ge=0, le=1_000_000)
    daily_demand: int = Field(..., ge=0, le=100_000)
    lead_time_days: int = Field(..., ge=1, le=365)


_DEMO_ORDERS: dict[str, dict[str, str]] = {
    "ORD-1001": {"status": "shipped", "carrier": "ups", "eta": "2026-12-30"},
    "ORD-1002": {"status": "processing", "carrier": "fedex", "eta": "2027-01-02"},
    "ORD-1003": {"status": "delivered", "carrier": "dhl", "eta": "2026-12-27"},
}


def _handle_lookup_order_status(payload: BaseModel) -> dict[str, Any]:
    data = LookupOrderStatusInput.model_validate(payload, from_attributes=True)
    record = _DEMO_ORDERS.get(data.order_id)
    if record is None:
        return {"order_id": data.order_id, "found": False, "status": "unknown"}
    return {"order_id": data.order_id, "found": True, **record}


def _handle_calculate_restock_qty(payload: BaseModel) -> dict[str, Any]:
    data = CalculateRestockQtyInput.model_validate(payload, from_attributes=True)
    target_stock = data.daily_demand * data.lead_time_days
    recommended_qty = max(0, target_stock - data.current_stock)
    return {
        "sku": data.sku,
        "current_stock": data.current_stock,
        "target_stock": target_stock,
        "recommended_restock_qty": recommended_qty,
    }


def build_default_registry() -> ToolRegistry:
    """Create a ToolRegistry pre-populated with offline-safe demo tools."""
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="lookup_order_status",
            description="Look up deterministic offline status for a customer order ID.",
            input_model=LookupOrderStatusInput,
            allowed_callers=frozenset({"support-agent", "ops-agent"}),
            max_retries=1,
            timeout_seconds=2.0,
        ),
        _handle_lookup_order_status,
    )
    registry.register(
        ToolDefinition(
            name="calculate_restock_qty",
            description="Calculate deterministic restock quantity from stock, demand, and lead time.",
            input_model=CalculateRestockQtyInput,
            allowed_callers=frozenset({"inventory-agent", "ops-agent"}),
            max_retries=0,
            timeout_seconds=2.0,
        ),
        _handle_calculate_restock_qty,
    )
    return registry
