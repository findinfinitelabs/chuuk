"""Retry a Cosmos DB call that was throttled (HTTP 429, error 16500)."""

from __future__ import annotations

import re
import time
from typing import Callable, TypeVar

T = TypeVar("T")


def is_throttled(exc: Exception) -> bool:
    text = str(exc)
    return "16500" in text or "RetryAfterMs" in text or "TooManyRequests" in text


def retry_throttled(fn: Callable[[], T], attempts: int = 8, max_wait: float = 10.0, sleep=time.sleep) -> T:
    """Call ``fn`` and, while Cosmos answers "request rate is large", wait the
    time it asks for (or back off) and call it again. Other errors and the last
    failed attempt are raised. Two workers starting together can exhaust a
    shared RU/s pool for a moment; this rides that out."""
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            if not is_throttled(exc) or attempt == attempts - 1:
                raise
            asked = re.search(r"RetryAfterMs=(\d+)", str(exc))
            sleep(min(max(int(asked.group(1)) / 1000 if asked else 0, 0.25 * 2**attempt), max_wait))
    raise RuntimeError("unreachable")
