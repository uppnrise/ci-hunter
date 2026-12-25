from __future__ import annotations

from ci_hunter.github.client import (
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT_SECONDS,
    github_headers,
)
from ci_hunter.github.http import request_with_retry
from ci_hunter.github.safe_zip import MAX_DOWNLOAD_BYTES, iter_zip_texts
from ci_hunter.steps import StepDuration, parse_step_durations
from ci_hunter.validation import validate_repo


def fetch_run_step_durations(
    token: str,
    repo: str,
    run_id: int,
    *,
    base_url: str = DEFAULT_BASE_URL,
) -> list[StepDuration]:
    validate_repo(repo)
    response = request_with_retry(
        "GET",
        f"{base_url.rstrip('/')}/repos/{repo}/actions/runs/{run_id}/logs",
        headers=github_headers(token),
        follow_redirects=True,
        timeout=DEFAULT_TIMEOUT_SECONDS,
        max_bytes=MAX_DOWNLOAD_BYTES,
    )
    return _parse_zip_logs(response.content)


def _parse_zip_logs(zip_bytes: bytes) -> list[StepDuration]:
    durations: list[StepDuration] = []
    for name, text in iter_zip_texts(zip_bytes):
        job_name = _derive_job_name(name)
        durations.extend(_prefix_step_names(parse_step_durations(text), job_name))
    return durations


def _derive_job_name(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if name.lower().endswith(".txt"):
        name = name[:-4]
    return name


def _prefix_step_names(steps: list[StepDuration], job_name: str) -> list[StepDuration]:
    if not job_name:
        return steps
    return [
        StepDuration(name=f"{job_name}/{step.name}", duration_seconds=step.duration_seconds)
        for step in steps
    ]
