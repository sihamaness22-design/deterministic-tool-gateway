"""FastAPI TestClient tests for /health, /tools, /tools/invoke, and audit redaction."""

from fastapi.testclient import TestClient

from tool_gateway.app import create_app
from tool_gateway.audit import REDACTED, AuditLogger


def test_health_endpoint() -> None:
    client = TestClient(create_app())
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_list_tools_endpoint() -> None:
    client = TestClient(create_app())
    resp = client.get("/tools")
    assert resp.status_code == 200
    body = resp.json()
    names = [t["name"] for t in body["tools"]]
    assert names == ["calculate_restock_qty", "lookup_order_status"]
    for tool in body["tools"]:
        assert "input_schema" in tool
        assert "handler" not in tool


def test_invoke_valid_and_idempotent_replay() -> None:
    client = TestClient(create_app())
    payload = {
        "tool_name": "lookup_order_status",
        "arguments": {"order_id": "ORD-1001"},
        "idempotency_key": "idem-123",
        "caller_id": "support-agent",
        "trace_id": "trace-abc",
    }

    first = client.post("/tools/invoke", json=payload)
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["status"] == "ok"
    assert first_body["result"]["status"] == "shipped"

    second = client.post("/tools/invoke", json=payload)
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["status"] == "replayed"
    assert second_body["result"] == first_body["result"]


def test_invoke_disallowed_caller_rejected() -> None:
    client = TestClient(create_app())
    resp = client.post(
        "/tools/invoke",
        json={
            "tool_name": "calculate_restock_qty",
            "arguments": {
                "sku": "SKU-1",
                "current_stock": 1,
                "daily_demand": 2,
                "lead_time_days": 3,
            },
            "idempotency_key": "idem-403",
            "caller_id": "support-agent",
        },
    )
    assert resp.status_code == 403
    body = resp.json()
    assert body["status"] == "rejected"
    assert body["error_code"] == "CALLER_NOT_ALLOWED"


def test_invoke_validation_error_and_redacted_audit() -> None:
    audit_logger = AuditLogger()
    client = TestClient(create_app(audit_logger=audit_logger))

    resp = client.post(
        "/tools/invoke",
        json={
            "tool_name": "lookup_order_status",
            "arguments": {
                "order_id": "ORD-1001",
                "api_key": "sk-super-secret-value",
                "authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.secret",
            },
            "idempotency_key": "idem-422",
            "caller_id": "support-agent",
            "trace_id": "trace-redact",
        },
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["status"] == "rejected"
    assert body["error_code"] == "INVALID_ARGUMENTS"
    assert "eyJhbGciOiJIUzI1NiJ9" not in body["error_message"]

    assert len(audit_logger.records) == 1
    record = audit_logger.records[0]
    assert record["trace_id"] == "trace-redact"
    assert record["arguments"]["api_key"] == REDACTED
    assert record["arguments"]["authorization"] == REDACTED
