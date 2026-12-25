import hashlib
import hmac
import http.client
import json
import socket
import threading
import time
from http import HTTPStatus

import pytest

import ci_hunter.webhook_service as webhook_service
from ci_hunter.webhook_service import (
    _RequestMetrics,
    handle_request,
    handle_webhook_http,
    handle_webhook_request,
    serve_http,
)


def _enqueue_true(_event, _payload):
    return True


# --- handle_webhook_request -------------------------------------------------


def test_handle_webhook_request_enqueues_job():
    payload = {
        "action": "opened",
        "repository": {"full_name": "acme/repo"},
        "pull_request": {
            "number": 7,
            "head": {"sha": "abc123", "ref": "feature-x"},
        },
    }
    status, body = handle_webhook_request(
        event="pull_request",
        payload_text=json.dumps(payload),
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.OK
    assert body == "enqueued"


def test_handle_webhook_request_returns_ignored():
    status, body = handle_webhook_request(
        event="push",
        payload_text=json.dumps({"ref": "refs/heads/main"}),
        enqueue_handler=lambda _event, _payload: False,
    )

    assert status == HTTPStatus.ACCEPTED
    assert body == "ignored"


def test_handle_webhook_request_rejects_bad_json():
    status, body = handle_webhook_request(
        event="pull_request",
        payload_text="not-json",
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.BAD_REQUEST
    assert body == "invalid json"


def test_handle_webhook_request_rejects_non_object_json():
    status, body = handle_webhook_request(
        event="pull_request",
        payload_text="[1, 2]",
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.BAD_REQUEST
    assert body == "invalid json"


# --- handle_webhook_http ----------------------------------------------------


def test_handle_webhook_http_requires_event_header():
    status, body = handle_webhook_http(headers={}, body_text="{}", enqueue_handler=_enqueue_true)

    assert status == HTTPStatus.BAD_REQUEST
    assert body == "missing event"


def test_handle_webhook_http_handles_invalid_json():
    status, body = handle_webhook_http(
        headers={"X-GitHub-Event": "pull_request"},
        body_text="not-json",
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.BAD_REQUEST
    assert body == "invalid json"


def test_handle_webhook_http_enqueues_when_allowed():
    status, body = handle_webhook_http(
        headers={"X-GitHub-Event": "pull_request"},
        body_text="{}",
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.OK
    assert body == "enqueued"


def test_handle_webhook_http_accepts_case_insensitive_header():
    status, body = handle_webhook_http(
        headers={"x-github-event": "pull_request"},
        body_text="{}",
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.OK
    assert body == "enqueued"


# --- handle_request (bytes level) -------------------------------------------


def test_handle_request_returns_enqueued():
    status, body = handle_request(
        method="POST",
        headers={"X-GitHub-Event": "pull_request"},
        body_bytes=json.dumps({"ok": True}).encode("utf-8"),
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.OK
    assert body == b"enqueued"


def test_handle_request_rejects_non_post():
    status, body = handle_request(
        method="GET",
        headers={"X-GitHub-Event": "pull_request"},
        body_bytes=b"",
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.METHOD_NOT_ALLOWED
    assert body == b"method not allowed"


def test_handle_request_rejects_missing_event():
    status, body = handle_request(
        method="POST",
        headers={},
        body_bytes=b"{}",
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.BAD_REQUEST
    assert body == b"missing event"


def test_handle_request_rejects_invalid_utf8():
    status, body = handle_request(
        method="POST",
        headers={"X-GitHub-Event": "pull_request"},
        body_bytes=b"\xff\xfe",
        enqueue_handler=_enqueue_true,
    )

    assert status == HTTPStatus.BAD_REQUEST
    assert body == b"invalid utf-8"


def test_handle_request_rejects_payload_too_large():
    status, body = handle_request(
        method="POST",
        headers={"X-GitHub-Event": "pull_request"},
        body_bytes=b"{}",
        enqueue_handler=_enqueue_true,
        max_body_bytes=1,
    )

    assert status == HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    assert body == b"payload too large"


def test_handle_request_rejects_invalid_signature():
    status, body = handle_request(
        method="POST",
        headers={
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": "sha256=bad",
        },
        body_bytes=b"{}",
        enqueue_handler=_enqueue_true,
        shared_secret="secret",
    )

    assert status == HTTPStatus.UNAUTHORIZED
    assert body == b"invalid signature"


def test_handle_request_rejects_missing_signature():
    status, body = handle_request(
        method="POST",
        headers={"X-GitHub-Event": "pull_request"},
        body_bytes=b"{}",
        enqueue_handler=_enqueue_true,
        shared_secret="secret",
    )

    assert status == HTTPStatus.UNAUTHORIZED
    assert body == b"invalid signature"


def test_handle_request_accepts_valid_signature():
    body_bytes = b"{}"
    signature = hmac.new(b"secret", body_bytes, hashlib.sha256).hexdigest()
    status, body = handle_request(
        method="POST",
        headers={
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": f"sha256={signature}",
        },
        body_bytes=body_bytes,
        enqueue_handler=_enqueue_true,
        shared_secret="secret",
    )

    assert status == HTTPStatus.OK
    assert body == b"enqueued"


def test_handle_request_rejects_missing_auth_token():
    status, body = handle_request(
        method="POST",
        headers={"X-GitHub-Event": "pull_request"},
        body_bytes=b"{}",
        enqueue_handler=_enqueue_true,
        auth_token="token123",
    )

    assert status == HTTPStatus.UNAUTHORIZED
    assert body == b"unauthorized"


def test_handle_request_rejects_wrong_auth_token():
    status, body = handle_request(
        method="POST",
        headers={"X-GitHub-Event": "pull_request", "X-CI-HUNTER-TOKEN": "nope"},
        body_bytes=b"{}",
        enqueue_handler=_enqueue_true,
        auth_token="token123",
    )

    assert status == HTTPStatus.UNAUTHORIZED
    assert body == b"unauthorized"


def test_handle_request_accepts_valid_auth_token():
    status, body = handle_request(
        method="POST",
        headers={
            "X-GitHub-Event": "pull_request",
            "X-CI-HUNTER-TOKEN": "token123",
        },
        body_bytes=b"{}",
        enqueue_handler=_enqueue_true,
        auth_token="token123",
    )

    assert status == HTTPStatus.OK
    assert body == b"enqueued"


def test_handle_request_uses_constant_time_compare_for_auth_token(monkeypatch):
    captured: dict[str, tuple[str | None, str]] = {}

    def fake_compare_digest(provided: str | None, expected: str) -> bool:
        captured["args"] = (provided, expected)
        return True

    monkeypatch.setattr(webhook_service.hmac, "compare_digest", fake_compare_digest)

    status, body = handle_request(
        method="POST",
        headers={
            "X-GitHub-Event": "pull_request",
            "X-CI-HUNTER-TOKEN": "token123",
        },
        body_bytes=b"{}",
        enqueue_handler=_enqueue_true,
        auth_token="token123",
    )

    assert status == HTTPStatus.OK
    assert body == b"enqueued"
    assert captured["args"] == ("token123", "token123")


# --- serve_http (real sockets) ----------------------------------------------


def _send_request(server, method, body, headers):
    port = server.server_address[1]
    connection = http.client.HTTPConnection("127.0.0.1", port)
    connection.request(method, "/", body=body, headers=headers)
    response = connection.getresponse()
    payload = response.read()
    connection.close()
    return response.status, payload


def _send_raw_request(server, request_bytes):
    host, port = server.server_address
    with socket.create_connection((host, port), timeout=2) as sock:
        sock.sendall(request_bytes)
        sock.shutdown(socket.SHUT_WR)
        response = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            response += chunk
    header_bytes, _, body = response.partition(b"\r\n\r\n")
    status_line = header_bytes.split(b"\r\n", maxsplit=1)[0]
    status = int(status_line.split()[1])
    return status, body


def _serve_once(server):
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    return thread


def test_httpserver_handles_post_and_enqueues():
    captured = {}

    def enqueue_handler(event, payload):
        captured["event"] = event
        captured["payload"] = payload
        return True

    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=enqueue_handler, log_fn=lambda _msg: None)
    thread = _serve_once(server)

    status, payload = _send_request(
        server,
        "POST",
        body=json.dumps({"ok": True}),
        headers={"X-GitHub-Event": "pull_request"},
    )

    thread.join(timeout=1)
    server.server_close()

    assert status == 200
    assert payload == b"enqueued"
    assert captured["event"] == "pull_request"
    assert captured["payload"]["ok"] is True


def test_httpserver_rejects_get():
    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=lambda _msg: None)
    thread = _serve_once(server)

    status, payload = _send_request(server, "GET", body="", headers={})

    thread.join(timeout=1)
    server.server_close()

    assert status == 405
    assert payload == b"method not allowed"


def test_httpserver_requires_event_header():
    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=lambda _msg: None)
    thread = _serve_once(server)

    status, payload = _send_request(server, "POST", body="{}", headers={})

    thread.join(timeout=1)
    server.server_close()

    assert status == 400
    assert payload == b"missing event"


def test_httpserver_enforces_auth_token_and_signature():
    secret = "s3cret"
    body = b"{}"
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    server = serve_http(
        host="127.0.0.1",
        port=0,
        enqueue_handler=_enqueue_true,
        log_fn=lambda _msg: None,
        shared_secret=secret,
        auth_token="tok",
    )

    cases = [
        ({"X-GitHub-Event": "push"}, 401, b"unauthorized"),
        ({"X-GitHub-Event": "push", "X-CI-HUNTER-TOKEN": "tok"}, 401, b"invalid signature"),
        (
            {
                "X-GitHub-Event": "push",
                "X-CI-HUNTER-TOKEN": "tok",
                "X-Hub-Signature-256": f"sha256={signature}",
            },
            200,
            b"enqueued",
        ),
    ]
    for headers, expected_status, expected_body in cases:
        thread = _serve_once(server)
        status, payload = _send_request(server, "POST", body=body, headers=headers)
        thread.join(timeout=2)
        assert (status, payload) == (expected_status, expected_body)
    server.server_close()


def test_httpserver_rejects_oversize_before_dispatch(monkeypatch):
    called = {"count": 0}

    def fail_handle_request(**_kwargs):
        called["count"] += 1
        raise AssertionError("handle_request must not be called for oversized requests")

    monkeypatch.setattr(webhook_service, "handle_request", fail_handle_request)
    server = serve_http(
        host="127.0.0.1",
        port=0,
        enqueue_handler=_enqueue_true,
        log_fn=lambda _msg: None,
        max_body_bytes=1,
    )
    thread = _serve_once(server)

    status, payload = _send_request(
        server,
        "POST",
        body="{}",
        headers={"X-GitHub-Event": "pull_request"},
    )

    thread.join(timeout=1)
    server.server_close()

    assert status == 413
    assert payload == b"payload too large"
    assert called["count"] == 0


def test_httpserver_logs_structured_request_outcomes():
    logs: list[str] = []

    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=logs.append)
    thread = _serve_once(server)
    status_ok, _ = _send_request(server, "POST", body="{}", headers={"X-GitHub-Event": "pull_request"})
    thread.join(timeout=1)

    thread = _serve_once(server)
    status_bad, _ = _send_request(server, "POST", body="{}", headers={})
    thread.join(timeout=1)
    server.server_close()

    assert status_ok == 200
    assert status_bad == 400
    metric_lines = [line for line in logs if line.startswith("webhook_request ")]
    assert any("outcome=accepted" in line and "status=200" in line for line in metric_lines)
    assert any(
        "outcome=rejected" in line and "reason=missing_event" in line and "status=400" in line
        for line in metric_lines
    )


def test_httpserver_increments_reject_counters():
    logs: list[str] = []

    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=logs.append)

    for _ in range(2):
        thread = _serve_once(server)
        _send_request(server, "POST", body="{}", headers={})
        thread.join(timeout=1)

    server.server_close()

    metric_lines = [line for line in logs if line.startswith("webhook_request ")]
    reject_lines = [line for line in metric_lines if "reason=missing_event" in line]
    assert len(reject_lines) == 2
    assert "reject_count=1" in reject_lines[0]
    assert "reject_count=2" in reject_lines[1]


def test_httpserver_close_logs_metrics_summary():
    logs: list[str] = []

    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=logs.append)
    thread = _serve_once(server)
    _send_request(server, "POST", body="{}", headers={"X-GitHub-Event": "pull_request"})
    thread.join(timeout=1)
    thread = _serve_once(server)
    _send_request(server, "POST", body="{}", headers={})
    thread.join(timeout=1)
    server.server_close()

    assert logs[-1] == "webhook_metrics total=2 accepted=1 rejected=1 reject_reasons=missing_event:1"


def test_httpserver_close_logs_empty_summary():
    logs: list[str] = []
    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=logs.append)
    server.server_close()

    assert logs == ["webhook_metrics total=0 accepted=0 rejected=0 reject_reasons=none"]


def test_httpserver_rejects_missing_content_length_before_dispatch(monkeypatch):
    called = {"count": 0}

    def fail_handle_request(**_kwargs):
        called["count"] += 1
        raise AssertionError("handle_request must not be called without content-length")

    monkeypatch.setattr(webhook_service, "handle_request", fail_handle_request)
    server = serve_http(
        host="127.0.0.1",
        port=0,
        enqueue_handler=_enqueue_true,
        log_fn=lambda _msg: None,
        max_body_bytes=4,
    )
    thread = _serve_once(server)

    status, payload = _send_raw_request(
        server,
        (
            b"POST / HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"X-GitHub-Event: pull_request\r\n"
            b"Connection: close\r\n"
            b"\r\n"
            b'{"ok":true}'
        ),
    )

    thread.join(timeout=1)
    server.server_close()

    assert status == 411
    assert payload == b"missing content-length"
    assert called["count"] == 0


def test_httpserver_rejects_chunked_transfer_encoding_before_dispatch(monkeypatch):
    called = {"count": 0}

    def fail_handle_request(**_kwargs):
        called["count"] += 1
        raise AssertionError("handle_request must not be called for chunked requests")

    monkeypatch.setattr(webhook_service, "handle_request", fail_handle_request)
    server = serve_http(
        host="127.0.0.1",
        port=0,
        enqueue_handler=_enqueue_true,
        log_fn=lambda _msg: None,
        max_body_bytes=4,
    )
    thread = _serve_once(server)

    status, payload = _send_raw_request(
        server,
        (
            b"POST / HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"X-GitHub-Event: pull_request\r\n"
            b"Transfer-Encoding: chunked\r\n"
            b"Connection: close\r\n"
            b"\r\n"
            b"a\r\n0123456789\r\n0\r\n\r\n"
        ),
    )

    thread.join(timeout=1)
    server.server_close()

    assert status == 400
    assert payload == b"unsupported transfer encoding"
    assert called["count"] == 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), ("abc", None), ("-1", None), ("0", 0), ("12", 12)],
)
def test_parse_content_length(value, expected):
    assert webhook_service._parse_content_length(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, False), ("", False), ("identity", False), (" Identity ", False), ("chunked", True)],
)
def test_has_unsupported_transfer_encoding(value, expected):
    assert webhook_service._has_unsupported_transfer_encoding(value) is expected


def test_normalize_reason():
    assert webhook_service._normalize_reason(b"  Payload Too  Large ") == "payload_too_large"
    assert webhook_service._normalize_reason(b"   ") == "unknown"


# --- hardening --------------------------------------------------------------


def test_serve_http_returns_threading_server_with_daemon_threads():
    from http.server import ThreadingHTTPServer

    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=lambda _m: None)
    try:
        assert isinstance(server, ThreadingHTTPServer)
        assert server.daemon_threads is True
        assert server.RequestHandlerClass.timeout == webhook_service.REQUEST_TIMEOUT_SECONDS
        assert server.RequestHandlerClass.timeout > 0
    finally:
        server.server_close()


def test_request_metrics_counters_are_consistent_under_concurrency():
    metrics = _RequestMetrics()
    threads_count = 8
    per_thread = 500

    def worker(index):
        for i in range(per_thread):
            if (index + i) % 2 == 0:
                metrics.record_line(method="POST", status=HTTPStatus.OK, payload=b"enqueued")
            else:
                metrics.record_line(method="POST", status=HTTPStatus.BAD_REQUEST, payload=b"missing event")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(threads_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    total = threads_count * per_thread
    assert metrics.total_requests == total
    assert metrics.accepted_requests + metrics.rejected_requests == total
    assert metrics.reject_reason_counts["missing_event"] == metrics.rejected_requests
    assert f"total={total} " in metrics.summary_line()


def test_request_metrics_reject_counts_are_unique_per_reason():
    metrics = _RequestMetrics()
    seen: list[str] = []
    seen_lock = threading.Lock()

    def worker():
        for _ in range(200):
            line = metrics.record_line(method="POST", status=HTTPStatus.BAD_REQUEST, payload=b"missing event")
            with seen_lock:
                seen.append(line)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    counts = [line.split("reject_count=")[1].split()[0] for line in seen]
    assert sorted(int(c) for c in counts) == list(range(1, 801))


def test_httpserver_serves_concurrent_requests_with_consistent_metrics():
    logs: list[str] = []
    logs_lock = threading.Lock()

    def log_fn(message):
        with logs_lock:
            logs.append(message)

    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=log_fn)
    serving = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    serving.start()

    results: list[int] = []
    results_lock = threading.Lock()

    def client():
        status, _ = _send_request(server, "POST", body="{}", headers={"X-GitHub-Event": "push"})
        with results_lock:
            results.append(status)

    clients = [threading.Thread(target=client) for _ in range(10)]
    for thread in clients:
        thread.start()
    for thread in clients:
        thread.join(timeout=5)

    server.shutdown()
    serving.join(timeout=2)
    server.server_close()

    assert results == [200] * 10
    assert logs[-1] == "webhook_metrics total=10 accepted=10 rejected=0 reject_reasons=none"


def test_httpserver_stalled_client_does_not_block_other_requests():
    server = serve_http(host="127.0.0.1", port=0, enqueue_handler=_enqueue_true, log_fn=lambda _m: None)
    server.RequestHandlerClass.timeout = 0.5
    serving = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    serving.start()

    host, port = server.server_address
    stalled = socket.create_connection((host, port), timeout=5)
    try:
        # Partial request line only; the server worker is now stuck reading.
        stalled.sendall(b"POST / HTTP/1.1\r\nHost: x\r\nContent-Le")

        started = time.monotonic()
        status, payload = _send_request(server, "POST", body="{}", headers={"X-GitHub-Event": "push"})
        elapsed = time.monotonic() - started

        assert (status, payload) == (200, b"enqueued")
        assert elapsed < 0.4

        # The stalled connection is eventually dropped by the server timeout.
        stalled.settimeout(5)
        try:
            assert stalled.recv(4096) == b""
        except ConnectionResetError:
            pass
    finally:
        stalled.close()
        server.shutdown()
        serving.join(timeout=2)
        server.server_close()
