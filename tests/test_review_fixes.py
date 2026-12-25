"""Regression tests for the repository-review fixes (limits, upsert, validation, caching)."""
import io
import zipfile
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from ci_hunter.github.client import DEFAULT_BASE_URL, GitHubActionsClient
from ci_hunter.github.comments import REPORT_MARKER, upsert_pr_comment
from ci_hunter.github.safe_zip import UnsafeArchiveError, iter_zip_texts
from ci_hunter.validation import is_valid_commit, is_valid_repo, validate_repo

REPO = "acme/repo"


def _run_payload(run_id):
    return {
        "id": run_id,
        "run_number": run_id,
        "status": "completed",
        "conclusion": "success",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:01:00Z",
        "head_sha": "abc",
        "workflow_id": 7,
        "name": "ci",
        "run_started_at": "2026-01-01T00:00:05Z",
    }


# --- client -----------------------------------------------------------------


@respx.mock
def test_list_workflow_runs_requests_completed_only_and_parses_metadata():
    route = respx.get(f"{DEFAULT_BASE_URL}/repos/{REPO}/actions/runs").mock(
        return_value=httpx.Response(200, json={"workflow_runs": [_run_payload(1)]})
    )

    runs = GitHubActionsClient(token="t").list_workflow_runs(REPO)

    assert route.calls.last.request.url.params["status"] == "completed"
    assert (runs[0].workflow_id, runs[0].name, runs[0].run_started_at) == (
        7,
        "ci",
        "2026-01-01T00:00:05Z",
    )


@respx.mock
def test_list_workflow_runs_stops_at_max_runs():
    route = respx.get(f"{DEFAULT_BASE_URL}/repos/{REPO}/actions/runs").mock(
        side_effect=lambda request: httpx.Response(
            200,
            headers={"Link": '<https://api.github.com/next>; rel="next"'},
            json={"workflow_runs": [_run_payload(1), _run_payload(2)]},
        )
    )

    runs = GitHubActionsClient(token="t").list_workflow_runs(REPO, per_page=2, max_runs=3)

    assert len(runs) == 3
    assert route.call_count == 2


def test_list_workflow_runs_rejects_bad_repo_before_any_request():
    with pytest.raises(ValueError):
        GitHubActionsClient(token="t").list_workflow_runs("../../orgs/x")


# --- comments ---------------------------------------------------------------


@respx.mock
def test_upsert_creates_comment_with_marker_when_none_exists():
    respx.get(f"{DEFAULT_BASE_URL}/repos/{REPO}/issues/5/comments").mock(
        return_value=httpx.Response(200, json=[])
    )
    post = respx.post(f"{DEFAULT_BASE_URL}/repos/{REPO}/issues/5/comments").mock(
        return_value=httpx.Response(201, json={"id": 11})
    )

    assert upsert_pr_comment("t", REPO, 5, "report") == 11
    assert REPORT_MARKER in post.calls.last.request.read().decode()


@respx.mock
def test_upsert_updates_existing_bot_comment():
    respx.get(f"{DEFAULT_BASE_URL}/repos/{REPO}/issues/5/comments").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 1, "user": {"type": "User"}, "body": f"{REPORT_MARKER} spoof"},
                {"id": 2, "user": {"type": "Bot"}, "body": f"{REPORT_MARKER}\nold"},
            ],
        )
    )
    patch = respx.patch(f"{DEFAULT_BASE_URL}/repos/{REPO}/issues/comments/2").mock(
        return_value=httpx.Response(200, json={"id": 2})
    )
    post = respx.post(f"{DEFAULT_BASE_URL}/repos/{REPO}/issues/5/comments")

    assert upsert_pr_comment("t", REPO, 5, "new report") == 2
    assert patch.called and not post.called
    assert "new report" in patch.calls.last.request.read().decode()


@respx.mock
def test_upsert_ignores_marker_from_non_bot_users():
    respx.get(f"{DEFAULT_BASE_URL}/repos/{REPO}/issues/5/comments").mock(
        return_value=httpx.Response(
            200, json=[{"id": 1, "user": {"type": "User"}, "body": REPORT_MARKER}]
        )
    )
    post = respx.post(f"{DEFAULT_BASE_URL}/repos/{REPO}/issues/5/comments").mock(
        return_value=httpx.Response(201, json={"id": 9})
    )

    assert upsert_pr_comment("t", REPO, 5, "report") == 9
    assert post.called


# --- zip limits ---------------------------------------------------------------


def _zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_iter_zip_texts_reads_files_and_skips_directories():
    data = _zip({"dir/": "", "dir/a.txt": "hello"})
    assert list(iter_zip_texts(data)) == [("dir/a.txt", "hello")]


def test_iter_zip_texts_rejects_oversized_entry_even_if_highly_compressed():
    data = _zip({"bomb.txt": "0" * 1_000_000})
    assert len(data) < 5_000
    with pytest.raises(UnsafeArchiveError):
        list(iter_zip_texts(data, max_entry_bytes=100_000))


def test_iter_zip_texts_rejects_total_size_and_entry_count():
    many = _zip({f"f{i}.txt": "x" * 10 for i in range(5)})
    with pytest.raises(UnsafeArchiveError):
        list(iter_zip_texts(many, max_entries=4))
    with pytest.raises(UnsafeArchiveError):
        list(iter_zip_texts(many, max_total_bytes=30))


def test_junit_parser_rejects_entity_expansion():
    from ci_hunter.junit import parse_junit_durations

    bomb = (
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        '<testsuite><testcase classname="&b;" name="t" time="1"/></testsuite>'
    )
    with pytest.raises(ValueError):
        parse_junit_durations(bomb)


# --- validation ---------------------------------------------------------------


@pytest.mark.parametrize("value", ["acme/repo", "a-b/c_d.e", "Acme/Repo-1"])
def test_valid_repos(value):
    assert is_valid_repo(value) and validate_repo(value) == value


@pytest.mark.parametrize(
    "value", ["acme", "acme/repo/extra", "../x", "acme/..", "a b/c", "acme/repo?x=1", "", None, 5]
)
def test_invalid_repos(value):
    assert not is_valid_repo(value)


def test_commit_validation():
    assert is_valid_commit("abc123")
    assert not is_valid_commit("../x") and not is_valid_commit("abc/def")


def test_webhook_payload_with_unsafe_repo_is_ignored():
    from ci_hunter.github.webhook import parse_pull_request_webhook

    payload = {
        "action": "opened",
        "repository": {"full_name": "../../orgs/x"},
        "pull_request": {"number": 1, "head": {"sha": "abc", "ref": "b"}},
    }
    assert parse_pull_request_webhook("pull_request", payload) is None
    payload["repository"]["full_name"] = "acme/repo"
    payload["pull_request"]["head"]["sha"] = "abc/../x"
    assert parse_pull_request_webhook("pull_request", payload) is None


# --- installation token cache -------------------------------------------------


@respx.mock
def test_installation_token_is_cached_until_near_expiry():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from ci_hunter.github.auth import GitHubAppAuth

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    expires = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    route = respx.post(f"{DEFAULT_BASE_URL}/app/installations/9/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_1", "expires_at": expires})
    )
    auth = GitHubAppAuth(app_id="1", installation_id="9", private_key_pem=pem)

    assert auth.get_installation_token().token == auth.get_installation_token().token
    assert route.call_count == 1

    soon = (datetime.now(UTC) + timedelta(seconds=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    route.mock(return_value=httpx.Response(201, json={"token": "ghs_2", "expires_at": soon}))
    auth._cached = None
    auth.get_installation_token()
    assert auth.get_installation_token().token == "ghs_2"
    assert route.call_count == 3  # near-expiry token is refreshed instead of reused


# --- storage / runner ---------------------------------------------------------


def test_sqlite_file_created_before_metadata_columns_is_upgraded(tmp_path):
    import sqlite3

    from ci_hunter.storage import Storage

    db = tmp_path / "old.db"
    connection = sqlite3.connect(db)
    connection.execute(
        "CREATE TABLE workflow_runs (repo TEXT NOT NULL, run_id INTEGER NOT NULL, "
        "run_number INTEGER NOT NULL, status TEXT, conclusion TEXT, created_at TEXT NOT NULL, "
        "updated_at TEXT NOT NULL, head_sha TEXT NOT NULL, PRIMARY KEY (repo, run_id))"
    )
    connection.execute(
        "INSERT INTO workflow_runs VALUES ('acme/repo', 1, 1, 'completed', 'success', "
        "'2026-01-01T00:00:00Z', '2026-01-01T00:00:10Z', 'abc')"
    )
    connection.commit()
    connection.close()

    storage = Storage(str(db))
    runs = storage.list_workflow_runs("acme/repo")

    assert len(runs) == 1 and runs[0].workflow_id is None


def test_runner_does_not_refetch_timings_already_stored():
    from ci_hunter.github.client import WorkflowRun
    from ci_hunter.runner import fetch_store_analyze
    from ci_hunter.steps import StepDuration
    from ci_hunter.storage import Storage

    class Auth:
        def get_installation_token(self):
            return type("T", (), {"token": "t", "expires_at": "x"})()

    class Client:
        def list_workflow_runs(self, repo):
            return [
                WorkflowRun(i, i, "completed", "success", "2026-01-01T00:00:00Z",
                            "2026-01-01T00:00:10Z", "abc")
                for i in (1, 2)
            ]

    storage = Storage(":memory:")
    fetched = []

    def step_fetcher(*, token, repo, run_id):
        fetched.append(run_id)
        return [StepDuration("build/x", 1.0)]

    kwargs = dict(auth=Auth(), client_factory=lambda _t: Client(), storage=storage,
                  repo=REPO, min_delta_pct=0.2, baseline_strategy="median",
                  step_fetcher=step_fetcher)
    fetch_store_analyze(**kwargs)
    fetch_store_analyze(**kwargs)

    assert fetched == [1, 2]


def test_runner_skips_duration_downloads_for_unsuccessful_runs():
    from ci_hunter.github.client import WorkflowRun
    from ci_hunter.runner import fetch_store_analyze
    from ci_hunter.steps import StepDuration
    from ci_hunter.storage import Storage

    class Auth:
        def get_installation_token(self):
            return type("T", (), {"token": "t", "expires_at": "x"})()

    class Client:
        def list_workflow_runs(self, repo):
            return [
                WorkflowRun(1, 1, "completed", "failure", "2026-01-01T00:00:00Z",
                            "2026-01-01T00:00:10Z", "abc"),
                WorkflowRun(2, 2, "completed", "success", "2026-01-01T00:00:00Z",
                            "2026-01-01T00:00:10Z", "abc"),
            ]

    fetched = []

    def step_fetcher(*, token, repo, run_id):
        fetched.append(run_id)
        return [StepDuration("build/x", 1.0)]

    fetch_store_analyze(auth=Auth(), client_factory=lambda _t: Client(),
                        storage=Storage(":memory:"), repo=REPO, min_delta_pct=0.2,
                        baseline_strategy="median", step_fetcher=step_fetcher)

    assert fetched == [2]


# --- cli ----------------------------------------------------------------------


def test_cli_rejects_invalid_repo():
    from ci_hunter.cli import main

    with pytest.raises(ValueError):
        main(["--repo", "../../x", "--dry-run"], env={}, out=io.StringIO())


def test_cli_passes_change_point_options_and_config_keys(tmp_path):
    from ci_hunter.cli import main

    config = tmp_path / "c.yml"
    config.write_text("change_point_min_delta_pct: 0.5\n", encoding="utf-8")
    seen = {}

    def runner(**kwargs):
        seen.update(kwargs)
        raise SystemExit(0)

    with pytest.raises(SystemExit):
        main(
            ["--repo", REPO, "--dry-run", "--config", str(config),
             "--change-point-window", "5", "--db", ":memory:"],
            env={},
            runner=runner,
            auth_factory=lambda _e: object(),
            out=io.StringIO(),
        )

    assert seen["change_point_window"] == 5
    assert seen["change_point_min_delta_pct"] == 0.5


def test_cli_default_comment_poster_is_upsert():
    import inspect

    from ci_hunter import cli

    assert inspect.signature(cli.main).parameters["comment_poster"].default is upsert_pr_comment
    assert cli.DEFAULT_DB != ":memory:"


# --- second review round -------------------------------------------------------


def test_timings_run_limit_is_applied_per_workflow():
    from ci_hunter.github.client import WorkflowRun
    from ci_hunter.runner import fetch_store_analyze
    from ci_hunter.steps import StepDuration
    from ci_hunter.storage import Storage

    def run(run_id, number, workflow_id, minute):
        return WorkflowRun(
            run_id, number, "completed", "success", f"2026-01-01T00:{minute:02d}:00Z",
            f"2026-01-01T00:{minute:02d}:10Z", "abc", workflow_id=workflow_id, name=str(workflow_id),
        )

    # Workflow 1 has huge run numbers, workflow 2 small ones: a global run_number sort
    # would pick only workflow 1's runs.
    runs = [run(i, 5000 + i, 1, i) for i in range(1, 6)] + [run(100 + i, i, 2, i) for i in range(1, 4)]

    class Auth:
        def get_installation_token(self):
            return type("T", (), {"token": "t", "expires_at": "x"})()

    class Client:
        def list_workflow_runs(self, repo):
            return runs

    fetched = []

    def step_fetcher(*, token, repo, run_id):
        fetched.append(run_id)
        return [StepDuration("build/x", 1.0)]

    fetch_store_analyze(auth=Auth(), client_factory=lambda _t: Client(), storage=Storage(":memory:"),
                        repo=REPO, min_delta_pct=0.2, baseline_strategy="median",
                        step_fetcher=step_fetcher, timings_run_limit=2)

    assert sorted(fetched) == [4, 5, 102, 103]


@respx.mock
def test_retry_after_on_5xx_is_capped():
    from unittest import mock

    from ci_hunter.github.http import MAX_RATE_LIMIT_WAIT_SECONDS, request_with_retry

    url = "https://api.github.com/overloaded"
    respx.get(url).mock(
        side_effect=[
            httpx.Response(503, headers={"Retry-After": "3600"}),
            httpx.Response(200, json={"ok": True}),
        ]
    )

    with mock.patch("time.sleep") as sleeper:
        request_with_retry("GET", url, max_retries=1)

    assert sleeper.call_args.args[0] <= MAX_RATE_LIMIT_WAIT_SECONDS + 1


def test_zip_limits_ignore_entries_rejected_by_include():
    data = _zip({"report.xml": "<a/>", "coverage.bin": "0" * 1_000_000})

    names = [
        name
        for name, _ in iter_zip_texts(
            data, max_entry_bytes=1000, include=lambda n: n.endswith(".xml")
        )
    ]
    assert names == ["report.xml"]
    with pytest.raises(UnsafeArchiveError):
        list(iter_zip_texts(data, max_entry_bytes=1000))


def test_artifact_with_large_non_xml_file_still_yields_junit():
    from ci_hunter.github.artifacts import _parse_junit_zip

    junit = '<testsuite><testcase classname="a" name="b" time="1.5"/></testsuite>'
    data = _zip({"junit.xml": junit, "big.log": "x" * (60 * 1024 * 1024)})

    assert [d.name for d in _parse_junit_zip(data)] == ["a::b"]


def test_listener_treats_empty_secret_as_unconfigured(tmp_path, monkeypatch):
    from ci_hunter.webhook_listener_cmd import main

    monkeypatch.setenv("CI_HUNTER_WEBHOOK_SECRET", "")
    monkeypatch.delenv("CI_HUNTER_WEBHOOK_AUTH_TOKEN", raising=False)
    captured = {}

    class FakeServer:
        server_address = ("127.0.0.1", 1)

        def handle_request(self):
            pass

        def server_close(self):
            pass

    def factory(**kwargs):
        captured.update(kwargs)
        return FakeServer()

    out = io.StringIO()
    main(["--queue-file", str(tmp_path / "q.jsonl"), "--once"], server_factory=factory, out=out)

    assert captured["shared_secret"] is None
    assert "unauthenticated" in out.getvalue()


def test_legacy_rows_without_workflow_id_do_not_split_the_baseline():
    from ci_hunter.analyze import analyze_repo_runs
    from ci_hunter.github.client import WorkflowRun
    from ci_hunter.storage import Storage

    def run(run_id, minute, workflow_id, name, seconds):
        return WorkflowRun(
            run_id, run_id, "completed", "success", f"2026-01-01T00:{minute:02d}:00Z",
            f"2026-01-01T00:{minute:02d}:{seconds:02d}Z", "abc", workflow_id=workflow_id, name=name,
        )

    storage = Storage(":memory:")
    storage.save_workflow_runs(
        REPO,
        [run(1, 1, None, None, 10), run(2, 2, None, None, 10)]
        + [run(i, i, 7, "CI", 10) for i in range(3, 6)]
        + [run(6, 6, 7, "CI", 30)],
    )

    result = analyze_repo_runs(storage, REPO, min_delta_pct=0.2)

    # Not prefixed with a workflow name, and only the attributable runs form the baseline.
    assert [r.metric for r in result.regressions] == ["run_duration_seconds"]
    assert result.regressions[0].baseline == 10
