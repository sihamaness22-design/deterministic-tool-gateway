"""Structured audit logger with automatic secret key/value and regex redaction."""

import json
import logging
import re
from collections import deque
from datetime import datetime, timezone
from typing import Any

REDACTED = "[REDACTED]"

_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "api_key",
        "apikey",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "password",
        "passwd",
        "bearer",
    }
)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]+=*"),
    re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;\"']+"),
)


def redact_value(value: Any) -> Any:
    """Recursively redact sensitive keys and secret patterns in dicts, lists, and strings."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.lower() in _SENSITIVE_KEYS:
                sanitized[key_str] = REDACTED
            else:
                sanitized[key_str] = redact_value(v)
        return sanitized
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        redacted = value
        for pattern in _SECRET_PATTERNS:
            redacted = pattern.sub(REDACTED, redacted)
        return redacted
    return value


class AuditLogger:
    """Structured JSON audit logger that redacts secrets before emitting records."""

    def __init__(self, logger_name: str = "tool_gateway.audit", max_records: int = 1000) -> None:
        self._logger = logging.getLogger(logger_name)
        self._records: deque[dict[str, Any]] = deque(maxlen=max_records)

    @property
    def records(self) -> list[dict[str, Any]]:
        """Return a copy of in-memory audit records (useful for testing)."""
        return list(self._records)

    def log_event(
        self,
        *,
        trace_id: str,
        caller_id: str,
        tool_name: str,
        status: str,
        latency_ms: float,
        arguments: dict[str, Any],
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        """Redact sensitive fields, store the audit record, and emit a structured log line."""
        record: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "trace_id": trace_id,
            "caller_id": caller_id,
            "tool_name": tool_name,
            "status": status,
            "latency_ms": round(latency_ms, 3),
            "arguments": redact_value(arguments),
            "error_code": error_code,
            "error_message": redact_value(error_message) if error_message else None,
        }
        self._records.append(record)
        self._logger.info(json.dumps(record, sort_keys=True, default=str))
        return record
