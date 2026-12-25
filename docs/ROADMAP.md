# Roadmap

## Done

1) GitHub Actions client + GitHub App auth
2) SQLite storage for runs, step timings, and test timings (with FK enforcement)
3) Basic step duration parsing from GitHub Actions log text (job-prefixed)
4) JUnit test duration parsing (XML)
5) CI artifact download + JUnit test duration extraction
6) Run duration extraction helper
7) Markdown regression report rendering (run/step/test sections)
8) JSON regression report rendering (includes timing counts)
9) GitHub PR comment posting helper
10) CLI end-to-end flow with dry-run and PR posting
11) Missing timing counts (attempted/failed) in reports
12) Pagination for workflow runs
13) Infer PR from branch/commit
14) Config system (YAML + env overrides)
15) Minimal retry/backoff policy for GitHub API calls
16) Optional output destinations (file or stdout in addition to PR comment)
17) Webhook groundwork (pull_request parsing + CLI pipeline runner)
18) In-process queue/worker groundwork (enqueue + worker loop)
19) Scheduler CLI to enqueue jobs into JSONL queue
20) Worker CLI to process JSONL queue jobs
21) Cross-platform queue file locking (fcntl/msvcrt)
22) Webhook HTTP handler building blocks
23) Stdlib HTTP webhook adapter (`serve_http`) wired to webhook handler stack
24) Webhook listener CLI lifecycle (`--once`, `serve_forever`, graceful shutdown, host/port config)
25) Webhook listener hardening (signature verification, body size limit, auth token)
26) Postgres storage backend support in `Storage` + Alembic initial migration scaffold
27) Postgres operationalization (docker compose profile + migration smoke + CI integration workflow)
28) Webhook listener observability (structured request metrics + reject counters)
29) Webhook body framing hardening (reject unsupported `Transfer-Encoding`, require valid `Content-Length`)
30) JUnit test outcome extraction + flaky test detection (markdown/json reporting)
31) Step/test change-point detection and reporting
32) Per-workflow, success-only run-duration baselines excluding queue time
33) Rate-limit aware retries (403/429 with `Retry-After`), capped run pagination, `status=completed` filter
34) Idempotent PR comment (create once, update in place)
35) Worker claim/ack with retry counter and dead-letter file
36) Download/zip size limits, `defusedxml`, repo/commit input validation
37) Configurable change-point window and threshold
38) Webhook HTTP layer consolidated into `webhook_service.py` (threaded, timeouts, unauthenticated-listener warning)
39) Alembic `0002` (run metadata + index) with a SQLite/Alembic schema parity test
40) `ruff` + `mypy` in CI, `LICENSE`

## Planned

### Near-term (next)
1) Provider abstraction + GitLab support
2) Branch-aware baselines (compare PR runs with default-branch history)
3) Packaged GitHub Action / container image
4) Production-grade listener deployment (TLS, WSGI/ASGI) or documented reverse-proxy setup

### Medium-term (from Architecture)
1) Attribution to touched files (git diff integration)
2) LLM explainer/remediator (optional, toggleable)
3) Slack/Teams notifications + GitHub check-runs
4) Artifact/log storage in object storage (S3-compatible)
5) Observability: metrics/tracing, rate limit handling, and runbook
6) Optional chunked webhook support behind feature flag (`CI_HUNTER_WEBHOOK_ALLOW_CHUNKED`) with bounded streaming read limits, plus reverse-proxy normalization guidance

## Repository review findings (2026-12-25)

Full tracking of the findings from the repository review. `Done` items are shipped in the
"review fixes" change; `Open` items are intentionally not addressed yet.

### Correctness / analysis
- Done: run durations mixed all workflows, queued/running/failed/cancelled runs and queue time. Now per workflow, success-only, measured from `run_started_at`.
- Done: samples were ordered by `run_number`, which is per workflow. Now ordered by `created_at`.
- Open: baselines still mix branches. Compare PR runs against default-branch history (store `head_branch`/`event`, add a branch filter).
- Done (review round 2): `timings_run_limit` was applied by global `run_number`, starving workflows with small run numbers; now per workflow ordered by `created_at`.
- Done (review round 2): legacy rows without `workflow_id` (after upgrading an old DB) were treated as an extra workflow and split baselines; they are now ignored once attributable runs exist.
- Open: the 200-run fetch window is shared by all workflows, so a rarely run workflow can end up with too little history. Expose `max_runs` in CLI/config or paginate per workflow (`/actions/workflows/{id}/runs`).
- Open: re-runs of the same run id overwrite `updated_at`/`run_started_at`; attempt-aware durations are not modelled.

### GitHub API usage
- Done: unbounded pagination (now `max_runs`, default 200) and no `status` filter (now `completed`).
- Done: secondary rate limits (`403` + `Retry-After` / `X-RateLimit-Remaining: 0`) were not retried; waits above 60 s fail fast.
- Done: installation token was requested twice per run; now cached until near expiry.
- Done (review round 2): a large `Retry-After` on a 5xx response could make the CLI sleep for hours; every wait is now capped at 60 s.
- Open: no ETag / conditional requests, so unchanged history is still re-listed every run.
- Open: no metrics/tracing for API usage and rate-limit headroom (see Observability below).

### Queue / worker
- Done: worker held the queue lock during analysis, so the listener could hit the 5 s lock timeout and drop jobs.
- Done: a failing job blocked the queue forever; now retried with `attempts` and dead-lettered after `--max-attempts`.
- Done: an exception replayed already-finished jobs (duplicate PR comments).
- Open: delivery is at-most-once per claim (a killed worker loses the claimed job). Move to a `.processing` file or a PostgreSQL queue with `SELECT ... FOR UPDATE SKIP LOCKED` for at-least-once.
- Open: no tooling to inspect or replay the `.dead` file.

### PR comments
- Done: a new comment was posted on every run; now created once and updated in place (hidden marker, bot-authored only).
- Open: the upsert gives up after 1000 comments and only recognises bot-authored comments, so a PR with more comments or a PAT-authenticated poster gets a new comment per run. Match on the authenticated login and search newest-first.
- Open: no GitHub check-run / commit status integration (already listed under medium-term).

### Storage / DB
- Done: default `:memory:` database discarded history; default is now `ci_hunter.db`, and already-stored timings are not refetched.
- Done: no index for per-workflow queries (Alembic `0002`); schema duplicated between `Storage._init_schema` and Alembic is now guarded by a parity test.
- Open: still two sources of truth for the schema. Consider SQLite via Alembic only, or SQLAlchemy Core models for both.
- Open: the default `ci_hunter.db` is created relative to the working directory, even for `--dry-run`. Resolve to a stable data dir and skip persistence on dry runs; also close `Storage` in `cli.main` (the looping worker leaves one SQLite connection per job).
- Open: `Storage._upgrade_sqlite_workflow_runs` can race when two processes upgrade an old file simultaneously (`duplicate column name`); catch it or re-check under a write lock.
- Open: no retention/pruning of old runs and samples.

### Security / robustness
- Done: unbounded log/artifact downloads and zip bombs (download cap, entry/size caps on actually-read bytes).
- Done (review round 2): zip limits also counted non-XML entries, so a large log next to `report.xml` discarded the whole artifact; limits now apply to JUnit `.xml` entries only.
- Done (review round 2): an empty `CI_HUNTER_WEBHOOK_SECRET`/`..._AUTH_TOKEN` was treated as configured (accepting an empty HMAC key); empty now means unconfigured.
- Done: JUnit parsed with `xml.etree`; now `defusedxml`.
- Done: unvalidated `repo`/`commit` flowed into API URLs from CLI, queue file and webhook payloads.
- Done: single-threaded listener with no socket timeout (slowloris); now threaded with timeouts, and a startup warning when no secret/token is configured.
- Open: listener has no TLS and is not a production server. Document a reverse-proxy setup or move to a WSGI/ASGI app.
- Open: make the webhook secret or token mandatory (refuse to start) behind a `--insecure-no-auth` flag instead of only warning.
- Open: no SBOM / `pip-audit` step in CI.

### Dependencies / tooling
- Done: outdated pins (httpx 0.29, SQLAlchemy 2.1.10, psycopg 3.3.11, cryptography 51, ...), `actions/setup-python` v7.1.0, relaxed `httpx<0.30`.
- Done: no `LICENSE` (MIT added; change if another licence is preferred).
- Done: no lint/type-check; `ruff` and `mypy` run in CI, unused imports and a mis-indented block removed.
- Open: `main` has no branch protection or required status checks (`tests`, `postgres-integration`); this is a repository setting.
- Open: Python 3.14 is only exercised in CI, not verified locally for this change.
- Open: no repository topics, releases or tags; no release automation / PyPI publishing.

### Code structure
- Done: ten thin webhook delegation modules collapsed into `webhook_service.py`.
- Done: GitHub request headers were repeated in every module; now `github_headers(token)`.
- Open: `github/webhook_*.py` (handler, pipeline, runner, cli, entry, bridge, queue_worker, ...) are a second, similarly fragmented layer and could be consolidated the same way.
- Open: per-module helpers still take `token`/`base_url` separately instead of going through `GitHubActionsClient`.

### Docs / packaging
- Done: README/ARCHITECTURE/CONFIG/QUEUE updated, `CHANGELOG.md` added.
- Open: README and ARCHITECTURE still mix "target architecture" with "implemented"; split into separate documents.
- Open: no packaged GitHub Action or container image for drop-in use on a PR workflow.
