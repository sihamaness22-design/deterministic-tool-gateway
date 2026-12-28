"""Unit tests for IdempotencyStore replay, conflict detection, and TTL expiration."""

import time

import pytest

from tool_gateway.idempotency import (
    IdempotencyConflictError,
    IdempotencyStore,
    compute_payload_hash,
)
from tool_gateway.schemas import ToolCallResponse


def test_idempotency_replay_returns_replayed_status() -> None:
    store = IdempotencyStore(ttl_seconds=60.0)
    payload_hash = compute_payload_hash("lookup_order_status", {"order_id": "ORD-1001"})
    original = ToolCallResponse(
        status="ok",
        result={"order_id": "ORD-1001", "found": True},
        latency_ms=1.5,
        trace_id="trace-1",
    )
    store.put("support-agent", "key-1", payload_hash, original)

    replayed = store.get("support-agent", "key-1", payload_hash)
    assert replayed is not None
    assert replayed.status == "replayed"
    assert replayed.result == original.result


def test_idempotency_conflict_raises_error() -> None:
    store = IdempotencyStore(ttl_seconds=60.0)
    hash_a = compute_payload_hash("lookup_order_status", {"order_id": "ORD-1001"})
    hash_b = compute_payload_hash("lookup_order_status", {"order_id": "ORD-1002"})

    store.put(
        "support-agent",
        "key-1",
        hash_a,
        ToolCallResponse(status="ok", result={"order_id": "ORD-1001"}, trace_id="trace-1"),
    )

    with pytest.raises(IdempotencyConflictError) as exc_info:
        store.get("support-agent", "key-1", hash_b)

    assert exc_info.value.code == "IDEMPOTENCY_CONFLICT"
    assert exc_info.value.retryable is False


def test_idempotency_ttl_expiration() -> None:
    store = IdempotencyStore(ttl_seconds=0.05)
    payload_hash = compute_payload_hash("lookup_order_status", {"order_id": "ORD-1001"})
    store.put(
        "support-agent",
        "key-ttl",
        payload_hash,
        ToolCallResponse(status="ok", result={"ok": True}, trace_id="trace-ttl"),
    )

    time.sleep(0.08)
    assert store.get("support-agent", "key-ttl", payload_hash) is None


def test_idempotency_max_entries_evicts_oldest() -> None:
    store = IdempotencyStore(ttl_seconds=60.0, max_entries=2)
    h1 = compute_payload_hash("lookup_order_status", {"order_id": "ORD-1"})
    h2 = compute_payload_hash("lookup_order_status", {"order_id": "ORD-2"})
    h3 = compute_payload_hash("lookup_order_status", {"order_id": "ORD-3"})

    store.put("agent", "k1", h1, ToolCallResponse(status="ok", result=1, trace_id="t1"))
    store.put("agent", "k2", h2, ToolCallResponse(status="ok", result=2, trace_id="t2"))
    store.put("agent", "k3", h3, ToolCallResponse(status="ok", result=3, trace_id="t3"))

    assert store.get("agent", "k1", h1) is None
    assert store.get("agent", "k2", h2) is not None
    assert store.get("agent", "k3", h3) is not None
