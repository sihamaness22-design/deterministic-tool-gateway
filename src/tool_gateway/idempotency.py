"""Thread-safe in-memory idempotency store with TTL and payload-hash conflict detection."""

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any

from tool_gateway.registry import ToolGatewayError
from tool_gateway.schemas import ToolCallResponse


class IdempotencyConflictError(ToolGatewayError):
    """Raised when an idempotency key is reused with a different request payload."""

    def __init__(self, caller_id: str, idempotency_key: str) -> None:
        super().__init__(
            code="IDEMPOTENCY_CONFLICT",
            message=(
                f"Idempotency key '{idempotency_key}' for caller '{caller_id}' "
                "was already used with a different payload."
            ),
            retryable=False,
        )


@dataclass(frozen=True)
class _IdempotencyRecord:
    payload_hash: str
    response: ToolCallResponse
    expires_at: float


def compute_payload_hash(tool_name: str, arguments: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 digest of the tool name and canonical JSON arguments."""
    canonical = json.dumps(
        {"tool_name": tool_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class IdempotencyStore:
    """Thread-safe in-memory idempotency store keyed by (caller_id, idempotency_key)."""

    def __init__(self, ttl_seconds: float = 3600.0, max_entries: int = 10_000) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive.")
        if max_entries <= 0:
            raise ValueError("max_entries must be positive.")
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._records: dict[tuple[str, str], _IdempotencyRecord] = {}

    def _purge_expired(self, now: float) -> None:
        expired_keys = [
            key for key, record in self._records.items() if record.expires_at <= now
        ]
        for key in expired_keys:
            del self._records[key]

    def get(
        self,
        caller_id: str,
        idempotency_key: str,
        payload_hash: str,
    ) -> ToolCallResponse | None:
        """Return a replayed response if present and matching, or raise IdempotencyConflictError."""
        now = time.monotonic()
        key = (caller_id, idempotency_key)
        with self._lock:
            self._purge_expired(now)
            record = self._records.get(key)
            if record is None:
                return None
            if record.payload_hash != payload_hash:
                raise IdempotencyConflictError(caller_id, idempotency_key)
            return record.response.model_copy(update={"status": "replayed"})

    def put(
        self,
        caller_id: str,
        idempotency_key: str,
        payload_hash: str,
        response: ToolCallResponse,
    ) -> None:
        """Store a completed response for future idempotent replays."""
        now = time.monotonic()
        key = (caller_id, idempotency_key)
        with self._lock:
            self._purge_expired(now)
            if key not in self._records and len(self._records) >= self._max_entries:
                oldest_key = next(iter(self._records))
                del self._records[oldest_key]
            self._records[key] = _IdempotencyRecord(
                payload_hash=payload_hash,
                response=response.model_copy(),
                expires_at=now + self._ttl_seconds,
            )
