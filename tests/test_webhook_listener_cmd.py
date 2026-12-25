import io
import json

import pytest

from ci_hunter.webhook_listener_cmd import main


def test_webhook_listener_once_processes_single_request(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    captured = {}

    class FakeServer:
        def __init__(self, enqueue_handler):
            self.server_address = ("127.0.0.1", 9000)
            self._enqueue_handler = enqueue_handler
            self.handle_request_calls = 0
            self.serve_forever_calls = 0
            self.closed = False

        def handle_request(self):
            self.handle_request_calls += 1
            handled = self._enqueue_handler(
                "pull_request",
                {
                    "action": "opened",
                    "repository": {"full_name": "acme/repo"},
                    "pull_request": {
                        "number": 7,
                        "head": {"sha": "abc123", "ref": "feature-x"},
                    },
                },
            )
            captured["handled"] = handled

        def serve_forever(self):
            self.serve_forever_calls += 1

        def server_close(self):
            self.closed = True

    def factory(*, host, port, enqueue_handler, log_fn, shared_secret, auth_token, max_body_bytes):
        captured["host"] = host
        captured["port"] = port
        captured["log_fn"] = log_fn
        captured["shared_secret"] = shared_secret
        captured["auth_token"] = auth_token
        captured["max_body_bytes"] = max_body_bytes
        server = FakeServer(enqueue_handler)
        captured["server"] = server
        return server

    output = io.StringIO()
    exit_code = main(
        [
            "--queue-file",
            str(queue_path),
            "--once",
            "--host",
            "127.0.0.1",
            "--port",
            "8081",
        ],
        server_factory=factory,
        out=output,
    )

    assert exit_code == 0
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8081
    assert captured["handled"] is True
    server = captured["server"]
    assert server.handle_request_calls == 1
    assert server.serve_forever_calls == 0
    assert server.closed is True
    assert "listening on 127.0.0.1:9000" in output.getvalue()
    line = queue_path.read_text(encoding="utf-8").strip()
    payload = json.loads(line)
    assert payload["repo"] == "acme/repo"
    assert payload["pr_number"] == 7


def test_webhook_listener_serve_forever_and_graceful_shutdown(tmp_path):
    queue_path = tmp_path / "queue.jsonl"

    class FakeServer:
        server_address = ("127.0.0.1", 9001)

        def __init__(self):
            self.handle_request_calls = 0
            self.serve_forever_calls = 0
            self.closed = False

        def handle_request(self):
            self.handle_request_calls += 1

        def serve_forever(self):
            self.serve_forever_calls += 1
            raise KeyboardInterrupt

        def server_close(self):
            self.closed = True

    server = FakeServer()

    def factory(*, host, port, enqueue_handler, log_fn, shared_secret, auth_token, max_body_bytes):
        return server

    output = io.StringIO()
    exit_code = main(
        [
            "--queue-file",
            str(queue_path),
            "--host",
            "127.0.0.1",
            "--port",
            "8082",
        ],
        server_factory=factory,
        out=output,
    )

    assert exit_code == 0
    assert server.handle_request_calls == 0
    assert server.serve_forever_calls == 1
    assert server.closed is True
    assert "shutting down" in output.getvalue()


def test_webhook_listener_uses_env_defaults(tmp_path, monkeypatch):
    queue_path = tmp_path / "queue.jsonl"
    monkeypatch.setenv("CI_HUNTER_WEBHOOK_HOST", "0.0.0.0")
    monkeypatch.setenv("CI_HUNTER_WEBHOOK_PORT", "9999")
    monkeypatch.setenv("CI_HUNTER_WEBHOOK_SECRET", "secret123")
    monkeypatch.setenv("CI_HUNTER_WEBHOOK_AUTH_TOKEN", "token123")
    monkeypatch.setenv("CI_HUNTER_WEBHOOK_MAX_BODY_BYTES", "2048")
    captured = {}

    class FakeServer:
        server_address = ("0.0.0.0", 9999)

        def handle_request(self):
            return None

        def serve_forever(self):
            return None

        def server_close(self):
            return None

    def factory(*, host, port, enqueue_handler, log_fn, shared_secret, auth_token, max_body_bytes):
        captured["host"] = host
        captured["port"] = port
        captured["shared_secret"] = shared_secret
        captured["auth_token"] = auth_token
        captured["max_body_bytes"] = max_body_bytes
        return FakeServer()

    exit_code = main(
        ["--queue-file", str(queue_path), "--once"],
        server_factory=factory,
        out=io.StringIO(),
    )

    assert exit_code == 0
    assert captured["host"] == "0.0.0.0"
    assert captured["port"] == 9999
    assert captured["shared_secret"] == "secret123"
    assert captured["auth_token"] == "token123"
    assert captured["max_body_bytes"] == 2048


def test_webhook_listener_rejects_out_of_range_port(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    with pytest.raises(SystemExit):
        main(
            [
                "--queue-file",
                str(queue_path),
                "--once",
                "--port",
                "70000",
            ],
            server_factory=lambda **_kwargs: None,
            out=io.StringIO(),
        )


def test_webhook_listener_env_port_out_of_range_falls_back_default(tmp_path, monkeypatch):
    queue_path = tmp_path / "queue.jsonl"
    monkeypatch.setenv("CI_HUNTER_WEBHOOK_PORT", "70000")
    captured = {}

    class FakeServer:
        server_address = ("127.0.0.1", 8000)

        def handle_request(self):
            return None

        def serve_forever(self):
            return None

        def server_close(self):
            return None

    def factory(*, host, port, enqueue_handler, log_fn, shared_secret, auth_token, max_body_bytes):
        captured["host"] = host
        captured["port"] = port
        return FakeServer()

    exit_code = main(
        ["--queue-file", str(queue_path), "--once"],
        server_factory=factory,
        out=io.StringIO(),
    )

    assert exit_code == 0
    assert captured["port"] == 8000


def test_webhook_listener_env_max_body_bytes_fallback(tmp_path, monkeypatch):
    queue_path = tmp_path / "queue.jsonl"
    monkeypatch.setenv("CI_HUNTER_WEBHOOK_MAX_BODY_BYTES", "invalid")
    captured = {}

    class FakeServer:
        server_address = ("127.0.0.1", 8000)

        def handle_request(self):
            return None

        def serve_forever(self):
            return None

        def server_close(self):
            return None

    def factory(*, host, port, enqueue_handler, log_fn, shared_secret, auth_token, max_body_bytes):
        captured["max_body_bytes"] = max_body_bytes
        return FakeServer()

    exit_code = main(
        ["--queue-file", str(queue_path), "--once"],
        server_factory=factory,
        out=io.StringIO(),
    )

    assert exit_code == 0
    assert captured["max_body_bytes"] == 1024 * 1024


class _NoopServer:
    server_address = ("127.0.0.1", 8000)

    def handle_request(self):
        return None

    def serve_forever(self):
        return None

    def server_close(self):
        return None


def _noop_factory(*, host, port, enqueue_handler, log_fn, shared_secret, auth_token, max_body_bytes):
    return _NoopServer()


def _run_listener(tmp_path):
    output = io.StringIO()
    exit_code = main(
        ["--queue-file", str(tmp_path / "queue.jsonl"), "--once"],
        server_factory=_noop_factory,
        out=output,
    )
    assert exit_code == 0
    return output.getvalue()


def test_webhook_listener_warns_when_unauthenticated(tmp_path, monkeypatch):
    monkeypatch.delenv("CI_HUNTER_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("CI_HUNTER_WEBHOOK_AUTH_TOKEN", raising=False)

    lines = _run_listener(tmp_path).splitlines()

    assert lines[0] == (
        "warning: no CI_HUNTER_WEBHOOK_SECRET or CI_HUNTER_WEBHOOK_AUTH_TOKEN set; "
        "webhook requests are unauthenticated"
    )
    assert lines[1].startswith("listening on ")


@pytest.mark.parametrize(
    ("secret", "token"),
    [("secret123", None), (None, "token123"), ("secret123", "token123")],
)
def test_webhook_listener_no_warning_when_auth_configured(tmp_path, monkeypatch, secret, token):
    monkeypatch.delenv("CI_HUNTER_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("CI_HUNTER_WEBHOOK_AUTH_TOKEN", raising=False)
    if secret:
        monkeypatch.setenv("CI_HUNTER_WEBHOOK_SECRET", secret)
    if token:
        monkeypatch.setenv("CI_HUNTER_WEBHOOK_AUTH_TOKEN", token)

    output = _run_listener(tmp_path)

    assert "warning" not in output
    assert output.startswith("listening on ")


def test_webhook_listener_warns_when_auth_env_is_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("CI_HUNTER_WEBHOOK_SECRET", "")
    monkeypatch.delenv("CI_HUNTER_WEBHOOK_AUTH_TOKEN", raising=False)

    assert "unauthenticated" in _run_listener(tmp_path)
