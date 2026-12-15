import pytest

from src.utils.cosmos_retry import retry_throttled

THROTTLED = Exception("Error=16500, RetryAfterMs=166, Details='TooManyRequests (429)'")


def test_retries_throttling_then_succeeds():
    calls, waits = [], []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise THROTTLED
        return "ok"

    assert retry_throttled(fn, sleep=waits.append) == "ok"
    assert len(calls) == 3 and waits[0] == pytest.approx(0.25) and len(waits) == 2


def test_other_errors_are_not_retried():
    calls = []

    def fn():
        calls.append(1)
        raise ValueError("boom")

    with pytest.raises(ValueError):
        retry_throttled(fn, sleep=lambda s: None)
    assert len(calls) == 1


def test_gives_up_after_the_last_attempt():
    calls = []

    def fn():
        calls.append(1)
        raise THROTTLED

    with pytest.raises(Exception, match="16500"):
        retry_throttled(fn, attempts=3, sleep=lambda s: None)
    assert len(calls) == 3
