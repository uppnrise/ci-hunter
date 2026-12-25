from __future__ import annotations

from dataclasses import dataclass

from ci_hunter.github.http import request_with_retry
from ci_hunter.validation import validate_repo

DEFAULT_BASE_URL = "https://api.github.com"
DEFAULT_TIMEOUT_SECONDS = 10.0
GITHUB_ACCEPT_HEADER = "application/vnd.github+json"
GITHUB_API_VERSION = "2022-11-28"
HEADER_ACCEPT = "Accept"
HEADER_AUTHORIZATION = "Authorization"
HEADER_API_VERSION = "X-GitHub-Api-Version"
AUTH_SCHEME = "Bearer"
DEFAULT_PER_PAGE = 100
DEFAULT_MAX_RUNS = 200


def github_headers(token: str) -> dict[str, str]:
    return {
        HEADER_AUTHORIZATION: f"{AUTH_SCHEME} {token}",
        HEADER_ACCEPT: GITHUB_ACCEPT_HEADER,
        HEADER_API_VERSION: GITHUB_API_VERSION,
    }


@dataclass(frozen=True)
class WorkflowRun:
    id: int
    run_number: int
    status: str | None
    conclusion: str | None
    created_at: str
    updated_at: str
    head_sha: str
    workflow_id: int | None = None
    name: str | None = None
    run_started_at: str | None = None


class GitHubActionsClient:
    def __init__(self, token: str, base_url: str = DEFAULT_BASE_URL) -> None:
        self._token = token
        self._base_url = base_url.rstrip("/")

    def list_workflow_runs(
        self,
        repo: str,
        per_page: int = DEFAULT_PER_PAGE,
        *,
        max_runs: int | None = DEFAULT_MAX_RUNS,
        status: str | None = "completed",
    ) -> list[WorkflowRun]:
        """Fetch recent workflow runs, newest first, stopping at ``max_runs``.

        Only runs with the given ``status`` are requested (default ``completed``) so
        in-progress runs never pollute duration baselines. ``max_runs=None`` fetches
        every page.
        """
        validate_repo(repo)
        if max_runs is not None and max_runs < 1:
            raise ValueError("max_runs must be >= 1 when set")
        if max_runs is not None:
            per_page = min(per_page, max_runs)
        runs: list[WorkflowRun] = []
        page = 1
        while True:
            params: dict[str, str | int] = {"per_page": per_page, "page": page}
            if status:
                params["status"] = status
            response = request_with_retry(
                "GET",
                f"{self._base_url}/repos/{repo}/actions/runs",
                params=params,
                headers=github_headers(self._token),
                timeout=DEFAULT_TIMEOUT_SECONDS,
            )
            payload = response.json()

            for run in payload.get("workflow_runs", []):
                runs.append(
                    WorkflowRun(
                        id=run["id"],
                        run_number=run["run_number"],
                        status=run.get("status"),
                        conclusion=run.get("conclusion"),
                        created_at=run["created_at"],
                        updated_at=run["updated_at"],
                        head_sha=run["head_sha"],
                        workflow_id=run.get("workflow_id"),
                        name=run.get("name"),
                        run_started_at=run.get("run_started_at"),
                    )
                )
                if max_runs is not None and len(runs) >= max_runs:
                    return runs
            link_header = response.headers.get("Link", "")
            if 'rel="next"' not in link_header:
                break
            page += 1
        return runs
