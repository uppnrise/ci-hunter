# Config Notes

Configuration can be supplied via CLI flags or a YAML file passed with `--config`.

Current parameters:

- `GitHubAppAuth(app_id=..., installation_id=..., private_key_pem=...)` generates an installation token.
- `GitHubActionsClient(token=...)` expects that installation token.
- `analyze_repo_runs(..., min_delta_pct=..., baseline_strategy=..., min_history=..., history_window=...)`
  - `baseline_strategy` accepted values: `median`, `mean`, `trimmed_mean`
  - `min_history` is the minimum baseline run count required to evaluate regressions
  - `history_window` limits how many recent runs to consider for baseline regressions, step/test change-point detection, and flaky-test detection
  - `change_point_window` (default `3`) is the number of runs in each change-point comparison window; `change_point_min_delta_pct` defaults to `min_delta_pct`
- CLI (console script `ci-hunter`, entrypoint `ci_hunter.cli.main`) uses:
  - `GITHUB_APP_ID`, `GITHUB_INSTALLATION_ID`, `GITHUB_PRIVATE_KEY_PEM`
  - `--config` (YAML config file)
  - `--repo`, `--pr-number` (unless `--dry-run`), `--commit`/`--branch` (PR inference),
    `--min-delta-pct`, `--baseline-strategy`, `--db`, `--timings-run-limit`,
    `--min-history`, `--history-window`, `--change-point-window`, `--change-point-min-delta-pct`
  - `--format {md,json}`, `--dry-run`, `--output-file`, `--no-comment`
  - `--db` accepts SQLite (e.g. `ci_hunter.db`, `:memory:`, `sqlite:///:memory:`) and PostgreSQL URLs
    (e.g. `postgresql://user:pass@localhost:5432/ci_hunter`)
- Webhook listener CLI (console script `ci-hunter-webhook-listener`, entrypoint
  `ci_hunter.webhook_listener_cmd.main`) uses:
  - `--queue-file` (required), `--host`, `--port`, `--once`
  - env defaults: `CI_HUNTER_WEBHOOK_HOST`, `CI_HUNTER_WEBHOOK_PORT`
  - optional hardening env vars:
    - `CI_HUNTER_WEBHOOK_SECRET` (HMAC secret for `X-Hub-Signature-256`)
    - `CI_HUNTER_WEBHOOK_AUTH_TOKEN` (requires `X-CI-HUNTER-TOKEN`)
    - `CI_HUNTER_WEBHOOK_MAX_BODY_BYTES` (request body size limit)

This file lists the supported env vars, YAML keys, and CLI flags.

Notes:
- Step timings are prefixed with the job log filename (e.g., `build/Checkout`).
- JSON reports include timing fetch counts: `step_timings_attempted`, `step_timings_failed`,
  `test_timings_attempted`, `test_timings_failed`.
- Reports include step/test change-point sections; the window defaults to 3 runs and is configurable (`--change-point-window` / `change_point_window`).
- `--db` defaults to `ci_hunter.db` (persistent). Pass `:memory:` to discard history.
- `--repo` must be `owner/name`; anything else is rejected before any API call.
- Run-duration regressions are computed per workflow from successful, completed runs only.
- The PR comment is created once and updated in place (hidden marker `<!-- ci-hunter-report -->`, bot-authored comments only).
- The listener warns on startup when neither `CI_HUNTER_WEBHOOK_SECRET` nor `CI_HUNTER_WEBHOOK_AUTH_TOKEN` is set.
- Config precedence: CLI > config > defaults. Secrets remain env-only.
- Boolean values in config accept true/false (case-insensitive); invalid strings raise an error.
- `min_history` and `history_window` must be positive integers when set.
- GitHub API calls use a small retry/backoff policy for transient errors (5xx/429).
- Config supports `output_file` and `no_comment` if you prefer file output without posting.
- `CI_HUNTER_WEBHOOK_PORT` must be parseable as an integer in range `1..65535`;
  otherwise it falls back to default (`8000`).
- `--port` enforces range `1..65535`.
- `CI_HUNTER_WEBHOOK_MAX_BODY_BYTES` must be a positive integer; invalid values
  fall back to default (`1048576`).
- Listener hardening headers:
  - signature: `X-Hub-Signature-256` with `sha256=<hmac>`
  - auth token: `X-CI-HUNTER-TOKEN`
- Listener hardening status codes:
  - `401` for invalid/missing signature or auth token (when enabled)
  - `400` for unsupported `Transfer-Encoding`
  - `411` for missing/invalid `Content-Length` on POST requests
  - `413` for payloads larger than configured `CI_HUNTER_WEBHOOK_MAX_BODY_BYTES`
- Listener request body rules:
  - unsupported transfer encoding is rejected before webhook dispatch
  - POST requests must include valid `Content-Length`
  - oversize requests are rejected early when `Content-Length` exceeds the configured limit
  - `Transfer-Encoding: chunked` is intentionally unsupported in the current listener implementation
    (optional guarded support is tracked in roadmap)
- Listener observability logs:
  - per request: `webhook_request method=<...> status=<...> outcome=<...> reason=<...> reject_count=<...> total_count=<...>`
  - on shutdown: `webhook_metrics total=<...> accepted=<...> rejected=<...> reject_reasons=<...>`
- Migrations: `0001` initial schema, `0002` adds `workflow_id`, `name`, `run_started_at` to `workflow_runs` plus an index. SQLite files created by older versions are upgraded in place at startup.
- Migration scaffold is available via Alembic (`alembic.ini`, `migrations/`).
- Alembic runtime DB URL can be overridden via `CI_HUNTER_ALEMBIC_URL` (useful for
  migration smoke tests and ephemeral environments).
  - For PostgreSQL URLs, bare `postgresql://...` values are normalized to
    `postgresql+psycopg://...` for Alembic migration execution.
- Postgres integration tests use `CI_HUNTER_POSTGRES_TEST_URL`.
- PostgreSQL schema is migration-managed (Alembic). `Storage` auto-bootstraps schema
  only for SQLite.
