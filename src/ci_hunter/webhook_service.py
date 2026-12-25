"""Webhook HTTP service: request handling, auth checks and the HTTP listener."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.message import Message
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SIGNATURE_HEADER = "x-hub-signature-256"
SIGNATURE_PREFIX = "sha256="
AUTH_TOKEN_HEADER = "x-ci-hunter-token"
REQUEST_TIMEOUT_SECONDS = 10
SHUTDOWN_JOIN_SECONDS = 5.0


def handle_webhook_request(
    *,
    event: str,
    payload_text: str,
    enqueue_handler: Callable[[str, dict[str, Any]], bool],
) -> tuple[HTTPStatus, str]:
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        return HTTPStatus.BAD_REQUEST, "invalid json"
    if not isinstance(payload, dict):
        return HTTPStatus.BAD_REQUEST, "invalid json"

    handled = enqueue_handler(event, payload)
    if handled:
        return HTTPStatus.OK, "enqueued"
    return HTTPStatus.ACCEPTED, "ignored"


def handle_webhook_http(
    *,
    headers: Mapping[str, str] | Message,
    body_text: str,
    enqueue_handler: Callable[[str, dict[str, Any]], bool],
) -> tuple[HTTPStatus, str]:
    event = None
    for key, value in headers.items():
        if key.lower() == "x-github-event":
            event = value
            break
    if not event:
        return HTTPStatus.BAD_REQUEST, "missing event"
    return handle_webhook_request(
        event=event,
        payload_text=body_text,
        enqueue_handler=enqueue_handler,
    )


def handle_request(
    *,
    method: str,
    headers: Mapping[str, str] | Message,
    body_bytes: bytes,
    enqueue_handler: Callable[[str, dict[str, Any]], bool],
    max_body_bytes: int = 1024 * 1024,
    shared_secret: str | None = None,
    auth_token: str | None = None,
) -> tuple[HTTPStatus, bytes]:
    if method.upper() != "POST":
        return HTTPStatus.METHOD_NOT_ALLOWED, b"method not allowed"
    if len(body_bytes) > max_body_bytes:
        return HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"payload too large"
    normalized = {key.lower(): value for key, value in headers.items()}
    if auth_token is not None:
        provided = normalized.get(AUTH_TOKEN_HEADER)
        if provided is None or not hmac.compare_digest(provided, auth_token):
            return HTTPStatus.UNAUTHORIZED, b"unauthorized"
    if shared_secret is not None and not _is_valid_signature(normalized, body_bytes, shared_secret):
        return HTTPStatus.UNAUTHORIZED, b"invalid signature"
    try:
        body_text = body_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return HTTPStatus.BAD_REQUEST, b"invalid utf-8"
    status, body = handle_webhook_http(
        headers=headers,
        body_text=body_text,
        enqueue_handler=enqueue_handler,
    )
    return status, body.encode("utf-8")


def _is_valid_signature(headers: Mapping[str, str], body_bytes: bytes, shared_secret: str) -> bool:
    value = headers.get(SIGNATURE_HEADER)
    if value is None or not value.startswith(SIGNATURE_PREFIX):
        return False
    expected = hmac.new(
        shared_secret.encode("utf-8"),
        body_bytes,
        hashlib.sha256,
    ).hexdigest()
    provided = value[len(SIGNATURE_PREFIX) :]
    return hmac.compare_digest(provided, expected)


def serve_http(
    *,
    host: str,
    port: int,
    enqueue_handler: Callable[[str, dict[str, Any]], bool],
    log_fn: Callable[[str], None],
    max_body_bytes: int = 1024 * 1024,
    shared_secret: str | None = None,
    auth_token: str | None = None,
) -> ThreadingHTTPServer:
    metrics = _RequestMetrics()

    class WebhookHTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        # Default backlog of 5 resets connections when webhooks arrive in bursts.
        request_queue_size = 128

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._worker_threads: list[threading.Thread] = []
            self._worker_lock = threading.Lock()

        def process_request(self, request: Any, client_address: Any) -> None:
            # Daemon threads are not joined by ThreadingMixIn, so track them to
            # let server_close() wait for in-flight requests (needed for --once).
            thread = threading.Thread(
                target=self.process_request_thread,
                args=(request, client_address),
                daemon=True,
            )
            with self._worker_lock:
                self._worker_threads = [t for t in self._worker_threads if t.is_alive()]
                self._worker_threads.append(thread)
            thread.start()

        def server_close(self) -> None:
            deadline = time.monotonic() + SHUTDOWN_JOIN_SECONDS
            with self._worker_lock:
                threads = list(self._worker_threads)
            for thread in threads:
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
            log_fn(metrics.summary_line())
            super().server_close()

    class WebhookHandler(BaseHTTPRequestHandler):
        # Socket timeout so slow or stalled clients cannot hold a worker forever.
        timeout = REQUEST_TIMEOUT_SECONDS

        def do_POST(self) -> None:  # noqa: N802
            self._handle_with_method("POST")

        def do_GET(self) -> None:  # noqa: N802
            self._handle_with_method("GET")

        def log_message(self, format: str, *args: object) -> None:
            log_fn(format % args)

        def _respond(self, method: str, status: HTTPStatus, payload: bytes) -> None:
            log_fn(metrics.record_line(method=method, status=status, payload=payload))
            self.send_response(status.value)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _handle_with_method(self, method: str) -> None:
            if method == "POST":
                transfer_encoding = self.headers.get("Transfer-Encoding")
                if _has_unsupported_transfer_encoding(transfer_encoding):
                    self._respond(method, HTTPStatus.BAD_REQUEST, b"unsupported transfer encoding")
                    return

                content_length = _parse_content_length(self.headers.get("Content-Length"))
                if content_length is None:
                    self._respond(method, HTTPStatus.LENGTH_REQUIRED, b"missing content-length")
                    return
                if content_length > max_body_bytes:
                    self._respond(method, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"payload too large")
                    return
                try:
                    body = self.rfile.read(content_length) if content_length else b""
                except TimeoutError:
                    self.close_connection = True
                    return
            else:
                body = b""
            status, payload = handle_request(
                method=method,
                headers=self.headers,
                body_bytes=body,
                enqueue_handler=enqueue_handler,
                max_body_bytes=max_body_bytes,
                shared_secret=shared_secret,
                auth_token=auth_token,
            )
            self._respond(method, status, payload)

    return WebhookHTTPServer((host, port), WebhookHandler)


def _parse_content_length(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        length = int(value)
    except ValueError:
        return None
    if length < 0:
        return None
    return length


def _has_unsupported_transfer_encoding(value: str | None) -> bool:
    if value is None:
        return False
    normalized = value.strip().lower()
    return normalized not in {"", "identity"}


@dataclass
class _RequestMetrics:
    total_requests: int = 0
    accepted_requests: int = 0
    rejected_requests: int = 0
    reject_reason_counts: Counter[str] = field(default_factory=Counter)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def record_line(self, *, method: str, status: HTTPStatus, payload: bytes) -> str:
        status_code = status.value
        outcome = "accepted" if 200 <= status_code < 300 else "rejected"
        reason = "none"
        reject_count = 0
        with self._lock:
            self.total_requests += 1
            if outcome == "accepted":
                self.accepted_requests += 1
            else:
                self.rejected_requests += 1
                reason = _normalize_reason(payload)
                self.reject_reason_counts[reason] += 1
                reject_count = self.reject_reason_counts[reason]
            total_count = self.total_requests
        return (
            "webhook_request "
            f"method={method} "
            f"status={status_code} "
            f"outcome={outcome} "
            f"reason={reason} "
            f"reject_count={reject_count} "
            f"total_count={total_count}"
        )

    def summary_line(self) -> str:
        with self._lock:
            reject_parts = ",".join(
                f"{reason}:{count}"
                for reason, count in sorted(self.reject_reason_counts.items())
            )
            total = self.total_requests
            accepted = self.accepted_requests
            rejected = self.rejected_requests
        return (
            "webhook_metrics "
            f"total={total} "
            f"accepted={accepted} "
            f"rejected={rejected} "
            f"reject_reasons={reject_parts or 'none'}"
        )


def _normalize_reason(payload: bytes) -> str:
    raw = payload.decode("utf-8", errors="ignore").strip().lower()
    if not raw:
        return "unknown"
    return "_".join(raw.split())
