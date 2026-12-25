from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from ci_hunter.github.client import (
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT_SECONDS,
    github_headers,
)
from ci_hunter.github.http import request_with_retry
from ci_hunter.time_utils import parse_iso_datetime
from ci_hunter.validation import validate_repo


@dataclass(frozen=True)
class InferredPullRequest:
    number: int
    multiple_matches: bool


def infer_pr_number(
    *,
    token: str,
    repo: str,
    commit: str | None = None,
    branch: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
) -> InferredPullRequest | None:
    validate_repo(repo)
    if commit:
        pulls = _list_pulls_for_commit(token, repo, commit, base_url)
    elif branch:
        pulls = _list_pulls_for_branch(token, repo, branch, base_url)
    else:
        raise ValueError("commit or branch is required for PR inference")

    if not pulls:
        return None

    open_pulls = [pull for pull in pulls if pull.get("state") == "open"]
    candidates = open_pulls or pulls
    candidates.sort(
        key=lambda item: parse_iso_datetime(item.get("updated_at", "1970-01-01T00:00:00Z")),
        reverse=True,
    )
    selected = candidates[0]
    return InferredPullRequest(
        number=selected["number"],
        multiple_matches=len(candidates) > 1,
    )


def _list_pulls_for_commit(
    token: str,
    repo: str,
    commit: str,
    base_url: str,
) -> list[dict]:
    quoted_commit = quote(commit, safe="")
    response = request_with_retry(
        "GET",
        f"{base_url.rstrip('/')}/repos/{repo}/commits/{quoted_commit}/pulls",
        headers=github_headers(token),
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )
    return response.json()


def _list_pulls_for_branch(
    token: str,
    repo: str,
    branch: str,
    base_url: str,
) -> list[dict]:
    owner = repo.split("/")[0]
    response = request_with_retry(
        "GET",
        f"{base_url.rstrip('/')}/repos/{repo}/pulls",
        params={"state": "open", "head": f"{owner}:{branch}"},
        headers=github_headers(token),
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )
    return response.json()
