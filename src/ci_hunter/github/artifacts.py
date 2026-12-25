from __future__ import annotations

from ci_hunter.github.client import (
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT_SECONDS,
    github_headers,
)
from ci_hunter.github.http import request_with_retry
from ci_hunter.github.safe_zip import MAX_DOWNLOAD_BYTES, iter_zip_texts
from ci_hunter.junit import (
    TestDuration,
    TestOutcome,
    parse_junit_durations,
    parse_junit_test_outcomes,
)
from ci_hunter.validation import validate_repo


def fetch_junit_durations_from_artifacts(
    *,
    token: str,
    repo: str,
    run_id: int,
    base_url: str = DEFAULT_BASE_URL,
) -> list[TestDuration]:
    validate_repo(repo)
    artifacts = _list_artifacts(token, repo, run_id, base_url)
    durations: list[TestDuration] = []
    for artifact_id in artifacts:
        zip_bytes = _download_artifact_zip(token, repo, artifact_id, base_url)
        durations.extend(_parse_junit_zip(zip_bytes))
    return durations


def fetch_junit_test_outcomes_from_artifacts(
    *,
    token: str,
    repo: str,
    run_id: int,
    base_url: str = DEFAULT_BASE_URL,
) -> list[TestOutcome]:
    validate_repo(repo)
    artifacts = _list_artifacts(token, repo, run_id, base_url)
    outcomes: list[TestOutcome] = []
    for artifact_id in artifacts:
        zip_bytes = _download_artifact_zip(token, repo, artifact_id, base_url)
        outcomes.extend(_parse_junit_outcomes_zip(zip_bytes))
    return outcomes


def _list_artifacts(token: str, repo: str, run_id: int, base_url: str) -> list[int]:
    response = request_with_retry(
        "GET",
        f"{base_url.rstrip('/')}/repos/{repo}/actions/runs/{run_id}/artifacts",
        headers=github_headers(token),
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )
    payload = response.json()
    return [artifact["id"] for artifact in payload.get("artifacts", [])]


def _download_artifact_zip(
    token: str,
    repo: str,
    artifact_id: int,
    base_url: str,
) -> bytes:
    response = request_with_retry(
        "GET",
        f"{base_url.rstrip('/')}/repos/{repo}/actions/artifacts/{artifact_id}/zip",
        headers=github_headers(token),
        follow_redirects=True,
        timeout=DEFAULT_TIMEOUT_SECONDS,
        max_bytes=MAX_DOWNLOAD_BYTES,
    )
    return response.content


def _xml_texts(zip_bytes: bytes):
    for _name, text in iter_zip_texts(zip_bytes, include=lambda n: n.lower().endswith(".xml")):
        yield text


def _parse_junit_zip(zip_bytes: bytes) -> list[TestDuration]:
    durations: list[TestDuration] = []
    for text in _xml_texts(zip_bytes):
        durations.extend(parse_junit_durations(text))
    return durations


def _parse_junit_outcomes_zip(zip_bytes: bytes) -> list[TestOutcome]:
    outcomes: list[TestOutcome] = []
    for text in _xml_texts(zip_bytes):
        outcomes.extend(parse_junit_test_outcomes(text))
    return outcomes
