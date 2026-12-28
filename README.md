# Deterministic Tool Gateway

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-e92063.svg)](https://docs.pydantic.dev/)

A production-grade FastAPI gateway that sits between LLM agents and real tools to enforce strict Pydantic v2 validation, caller allowlists, idempotency, bounded retries/timeouts, and redacted audit logging.

**Repository:** https://github.com/sihamaness22-design/deterministic-tool-gateway

## Why Deterministic Gating Matters

LLM tool calls are non-deterministic by nature. Without a deterministic gateway in front of your tools, agents can:

- **Trigger duplicate mutations** when retries or network hiccups replay the same tool call.
- **Cause schema drift** by passing extra fields, wrong types, or out-of-bounds values.
- **Bypass authorization** if any agent can invoke privileged tools without explicit caller allowlists.
- **Leak secrets** into logs or error responses when raw arguments are echoed back.

`deterministic-tool-gateway` enforces a strict, fail-closed boundary before any tool handler executes.

## Architecture Overview

```mermaid
flowchart LR
    Agent["LLM Agent"] --> API["FastAPI Gateway (/tools/invoke)"]
    API --> Auth["Allowlist & Pydantic v2 Validation"]
    Auth --> Idem["Idempotency Store (TTL + Payload Hash)"]
    Idem -->|Cache Hit| Resp["ToolCallResponse (replayed)"]
    Idem -->|Cache Miss| Retry["Bounded Retry & Timeout Policy"]
    Retry --> Registry["ToolRegistry & Handlers"]
    Registry --> Audit["Redacted Audit Logger"]
    Audit --> Resp2["ToolCallResponse (ok / rejected / error)"]
```

## Quickstart (Windows)

### PowerShell

```powershell
git clone https://github.com/sihamaness22-design/deterministic-tool-gateway.git
cd deterministic-tool-gateway
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m pytest -v
```

### Command Prompt (`cmd.exe`)

```bat
git clone https://github.com/sihamaness22-design/deterministic-tool-gateway.git
cd deterministic-tool-gateway
python -m venv .venv
.venv\Scripts\activate.bat
pip install -e ".[dev]"
python -m pytest -v
```

### Run the Gateway Locally

```powershell
uvicorn tool_gateway.app:app --host 127.0.0.1 --port 8000 --reload
```

## Example API Requests & Responses

### `GET /health`

```json
{
  "status": "ok"
}
```

### `GET /tools`

Returns registered tool metadata and JSON schemas without exposing internal handlers:

```json
{
  "tools": [
    {
      "name": "calculate_restock_qty",
      "description": "Calculate deterministic restock quantity from stock, demand, and lead time.",
      "input_schema": { "..." : "..." },
      "allowed_callers": ["inventory-agent", "ops-agent"],
      "max_retries": 0,
      "timeout_seconds": 2.0
    },
    {
      "name": "lookup_order_status",
      "description": "Look up deterministic offline status for a customer order ID.",
      "input_schema": { "..." : "..." },
      "allowed_callers": ["ops-agent", "support-agent"],
      "max_retries": 1,
      "timeout_seconds": 2.0
    }
  ]
}
```

### `POST /tools/invoke` — Valid Execution

**Request:**

```json
{
  "tool_name": "lookup_order_status",
  "arguments": { "order_id": "ORD-1001" },
  "idempotency_key": "idem-123",
  "caller_id": "support-agent",
  "trace_id": "trace-abc"
}
```

**Response (`200 OK`):**

```json
{
  "status": "ok",
  "result": {
    "order_id": "ORD-1001",
    "found": true,
    "status": "shipped",
    "carrier": "ups",
    "eta": "2026-12-30"
  },
  "error_code": null,
  "error_message": null,
  "retryable": false,
  "latency_ms": 1.42,
  "trace_id": "trace-abc"
}
```

### `POST /tools/invoke` — Idempotent Replay

Sending the exact same `(caller_id, idempotency_key)` and `arguments` within the TTL returns `200 OK` with `"status": "replayed"` without re-executing the tool:

```json
{
  "status": "replayed",
  "result": {
    "order_id": "ORD-1001",
    "found": true,
    "status": "shipped",
    "carrier": "ups",
    "eta": "2026-12-30"
  },
  "error_code": null,
  "error_message": null,
  "retryable": false,
  "latency_ms": 0.31,
  "trace_id": "trace-abc"
}
```

### `POST /tools/invoke` — Disallowed Caller (`403 Forbidden`)

```json
{
  "status": "rejected",
  "result": null,
  "error_code": "CALLER_NOT_ALLOWED",
  "error_message": "Caller 'support-agent' is not allowed to invoke 'calculate_restock_qty'.",
  "retryable": false,
  "latency_ms": 0.25,
  "trace_id": "trace-403"
}
```

## Security & Reliability Notes

- **Secret Redaction**: `AuditLogger` and HTTP error responses automatically redact sensitive keys (`authorization`, `api_key`, `token`, `secret`, `password`, `bearer`) and bearer/key-value patterns before emitting logs or returning error messages.
- **Payload-Hash Conflict Detection**: `IdempotencyStore` computes a canonical SHA-256 hash of `(tool_name, arguments)`. Reusing an `idempotency_key` with different arguments raises `409 Conflict` (`IDEMPOTENCY_CONFLICT`) instead of replaying stale results.
- **Bounded Memory & Retries**: `IdempotencyStore` and `AuditLogger` enforce bounded capacities (`max_entries` / `max_records`), and `execute_with_retry()` enforces per-attempt timeouts with non-blocking executor shutdown.
