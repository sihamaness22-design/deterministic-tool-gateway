"""Pydantic v2 schemas for deterministic tool gateway requests, responses, and definitions."""

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class ToolCallRequest(BaseModel):
    """Inbound tool execution request from an LLM agent."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_name: str = Field(..., min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(..., min_length=1, max_length=128)
    caller_id: str = Field(..., min_length=1, max_length=128)
    trace_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=128)


class ToolCallResponse(BaseModel):
    """Normalized outbound response returned to the caller."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "rejected", "error", "replayed"]
    result: Any = None
    error_code: str | None = None
    error_message: str | None = None
    retryable: bool = False
    latency_ms: float = Field(default=0.0, ge=0.0)
    trace_id: str = Field(..., min_length=1, max_length=128)


class ToolDefinition(BaseModel):
    """Metadata and execution policy for a registered tool."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(..., min_length=1, max_length=512)
    input_model: type[BaseModel]
    allowed_callers: frozenset[str] = Field(default_factory=frozenset)
    max_retries: int = Field(default=0, ge=0, le=5)
    timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
