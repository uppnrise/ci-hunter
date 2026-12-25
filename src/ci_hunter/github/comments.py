from __future__ import annotations

from ci_hunter.github.client import (
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT_SECONDS,
    github_headers,
)
from ci_hunter.github.http import request_with_retry
from ci_hunter.validation import validate_repo

REPORT_MARKER = "<!-- ci-hunter-report -->"
COMMENTS_PER_PAGE = 100
MAX_COMMENT_PAGES = 10


def post_pr_comment(
    token: str,
    repo: str,
    pr_number: int,
    body: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
) -> int:
    validate_repo(repo)
    response = request_with_retry(
        "POST",
        f"{base_url.rstrip('/')}/repos/{repo}/issues/{pr_number}/comments",
        headers=github_headers(token),
        json={"body": body},
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )
    payload = response.json()
    return int(payload["id"])


def upsert_pr_comment(
    token: str,
    repo: str,
    pr_number: int,
    body: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
) -> int:
    """Create the CI Hunter report comment, or update the one posted earlier.

    The previous comment is recognised by a hidden marker and must have been written
    by a bot account, so a user quoting the marker cannot hijack the update.
    """
    validate_repo(repo)
    marked_body = body if REPORT_MARKER in body else f"{REPORT_MARKER}\n{body}"
    existing_id = _find_report_comment(token, repo, pr_number, base_url)
    if existing_id is None:
        return post_pr_comment(token, repo, pr_number, marked_body, base_url=base_url)
    response = request_with_retry(
        "PATCH",
        f"{base_url.rstrip('/')}/repos/{repo}/issues/comments/{existing_id}",
        headers=github_headers(token),
        json={"body": marked_body},
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )
    return int(response.json()["id"])


def _find_report_comment(token: str, repo: str, pr_number: int, base_url: str) -> int | None:
    found: int | None = None
    for page in range(1, MAX_COMMENT_PAGES + 1):
        response = request_with_retry(
            "GET",
            f"{base_url.rstrip('/')}/repos/{repo}/issues/{pr_number}/comments",
            params={"per_page": COMMENTS_PER_PAGE, "page": page},
            headers=github_headers(token),
            timeout=DEFAULT_TIMEOUT_SECONDS,
        )
        comments = response.json()
        for comment in comments:
            user = comment.get("user") or {}
            if user.get("type") == "Bot" and REPORT_MARKER in (comment.get("body") or ""):
                found = int(comment["id"])
        if len(comments) < COMMENTS_PER_PAGE:
            break
    return found
