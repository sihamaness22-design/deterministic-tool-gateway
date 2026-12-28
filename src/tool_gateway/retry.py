"""Bounded retry policy with deterministic/jittered backoff and per-call timeout."""

import concurrent.futures
import random
import time
from collections.abc import Callable
from typing import TypeVar

from tool_gateway.registry import ToolExecutionError, ToolGatewayError

T = TypeVar("T")


def execute_with_retry(
    fn: Callable[[], T],
    *,
    tool_name: str,
    max_retries: int,
    timeout_seconds: float,
    base_backoff_seconds: float = 0.02,
    jitter_seconds: float = 0.01,
) -> T:
    """Execute `fn` with per-attempt timeout and bounded retries on retryable errors."""
    attempts = max(0, max_retries) + 1
    last_error: ToolGatewayError | None = None

    for attempt in range(attempts):
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(fn)
            return future.result(timeout=timeout_seconds)
        except concurrent.futures.TimeoutError as exc:
            last_error = ToolExecutionError(
                tool_name,
                f"Timed out after {timeout_seconds:.2f}s.",
                retryable=True,
            )
            if attempt >= attempts - 1:
                raise last_error from exc
        except ToolGatewayError as exc:
            if not exc.retryable or attempt >= attempts - 1:
                raise
            last_error = exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        delay = base_backoff_seconds * (2**attempt) + random.uniform(0.0, jitter_seconds)
        time.sleep(delay)

    assert last_error is not None  # pragma: no cover
    raise last_error
