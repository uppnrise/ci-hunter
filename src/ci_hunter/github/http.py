from __future__ import annotations

import random
import time
from collections.abc import Iterable

import httpx

RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
# GitHub signals primary/secondary rate limits with 403 (or 429) plus these headers.
RATE_LIMIT_STATUS_CODES = {403, 429}
MAX_RATE_LIMIT_WAIT_SECONDS = 60.0


class DownloadTooLargeError(ValueError):
    """Raised when a response body exceeds the configured byte limit."""


def request_with_retry(
    method: str,
    url: str,
    *,
    max_retries: int = 2,
    retry_statuses: Iterable[int] = RETRY_STATUS_CODES,
    backoff_seconds: float = 0.5,
    max_bytes: int | None = None,
    **kwargs,
) -> httpx.Response:
    """Send a request, retrying transient failures and short rate limits.

    When ``max_bytes`` is set the body is streamed and ``DownloadTooLargeError`` is
    raised as soon as it grows past the limit, instead of buffering it all in memory.
    """
    attempts = 0
    retry_statuses_set = set(retry_statuses)
    while True:
        try:
            response = _send(method, url, max_bytes, **kwargs)
            if attempts < max_retries:
                wait = _retry_wait(response, attempts + 1, backoff_seconds, retry_statuses_set)
                if wait is not None:
                    attempts += 1
                    time.sleep(wait)
                    continue
            response.raise_for_status()
            return response
        except httpx.RequestError:
            if attempts >= max_retries:
                raise
            attempts += 1
            time.sleep(_compute_backoff(None, attempts, backoff_seconds))


def _send(method: str, url: str, max_bytes: int | None, **kwargs) -> httpx.Response:
    if max_bytes is None:
        return httpx.request(method, url, **kwargs)
    with httpx.stream(method, url, **kwargs) as streamed:
        declared = streamed.headers.get("Content-Length")
        if declared is not None and declared.isdigit() and int(declared) > max_bytes:
            raise DownloadTooLargeError(f"Response larger than {max_bytes} bytes")
        chunks: list[bytes] = []
        total = 0
        for chunk in streamed.iter_bytes():
            total += len(chunk)
            if total > max_bytes:
                raise DownloadTooLargeError(f"Response larger than {max_bytes} bytes")
            chunks.append(chunk)
        headers = [
            (key, value)
            for key, value in streamed.headers.multi_items()
            if key.lower() not in {"content-encoding", "content-length", "transfer-encoding"}
        ]
        return httpx.Response(
            streamed.status_code,
            headers=headers,
            content=b"".join(chunks),
            request=streamed.request,
        )


def _retry_wait(
    response: httpx.Response,
    attempt: int,
    base: float,
    retry_statuses: set[int],
) -> float | None:
    """Seconds to wait before retrying ``response``, or None if it should not be retried."""
    if _is_rate_limited(response):
        wait = _rate_limit_wait(response)
        if wait is None:
            return _compute_backoff(response, attempt, base)
        if wait > MAX_RATE_LIMIT_WAIT_SECONDS:
            # Waiting this long inside a CLI run is pointless; surface the 403/429 instead.
            return None
        return wait + _jitter(base)
    if response.status_code in retry_statuses:
        return _compute_backoff(response, attempt, base)
    return None


def _is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code not in RATE_LIMIT_STATUS_CODES:
        return False
    if response.status_code == 429:
        return True
    headers = response.headers
    return headers.get("Retry-After") is not None or headers.get("X-RateLimit-Remaining") == "0"


def _rate_limit_wait(response: httpx.Response) -> float | None:
    retry_after = _parse_retry_after(response)
    if retry_after is not None:
        return retry_after
    if response.headers.get("X-RateLimit-Remaining") == "0":
        reset = response.headers.get("X-RateLimit-Reset")
        if reset and reset.isdigit():
            return max(0.0, int(reset) - time.time())
    return None


def _compute_backoff(
    response: httpx.Response | None,
    attempts: int,
    base: float,
) -> float:
    retry_after = _parse_retry_after(response)
    if retry_after is not None:
        # Never sleep longer than the rate-limit cap, whatever status carried the header.
        return min(retry_after, MAX_RATE_LIMIT_WAIT_SECONDS) + _jitter(base)
    return base * (2 ** (attempts - 1)) + _jitter(base)


def _parse_retry_after(response: httpx.Response | None) -> float | None:
    if response is None:
        return None
    header = response.headers.get("Retry-After")
    if not header:
        return None
    try:
        return max(0.0, float(header))
    except ValueError:
        return None


def _jitter(base: float) -> float:
    return random.uniform(0, base * 0.1)
