# Changelog

## Unreleased

### Changed
- Run-duration analysis is per workflow, uses only completed successful runs and excludes queue time.
  Storage orders history by `created_at` (run numbers are per workflow).
- `GitHubActionsClient.list_workflow_runs` requests `status=completed` and stops at `max_runs` (default 200).
- PR comments are updated in place instead of a new comment per run.
- Default `--db` is now `ci_hunter.db` (was `:memory:`); timings of already-stored runs are not refetched.
- `ci-hunter-worker` no longer holds the queue lock while analysing; failed jobs are retried and then dead-lettered.
- Webhook HTTP modules were merged into `ci_hunter.webhook_service`; the listener is threaded and has timeouts.
- Dependencies refreshed (httpx 0.29, SQLAlchemy 2.1.10, psycopg 3.3.11, cryptography 51, ...); `actions/setup-python` pinned to v7.1.0.

### Added
- Rate-limit aware retries (403/429 + `Retry-After`), installation-token caching.
- Download and zip size limits, `defusedxml`, `owner/name` and commit validation.
- `--change-point-window`, `--change-point-min-delta-pct`, `--max-attempts`.
- Alembic migration `0002` and automatic upgrade of older SQLite files.
- `ruff` and `mypy` checks in CI; MIT `LICENSE`.

### Migration notes
- Run `alembic upgrade head` on PostgreSQL deployments before upgrading the app.
