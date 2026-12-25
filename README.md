# CI Hunter

CI Hunter is a small Python codebase for detecting CI run slowdowns. It currently:

- fetches GitHub Actions workflow runs, logs, and artifacts (via a GitHub App installation token),
- parses step timings (job-prefixed), JUnit test durations, and JUnit test outcomes (for recent runs),
- stores workflow runs, step timings, test timings, and test outcomes in SQLite (default) or PostgreSQL via `--db`/`database_url`,
- computes run-duration regressions with configurable baselines, **per workflow** and only from successful runs (queue time excluded),
- detects step/test duration change points from recent window shifts,
- detects flaky tests from historical outcomes,
- renders markdown/JSON reports (with per-run/step/test regression sections, change-point sections, flaky-test section, and missing-data counts) and can post PR comments (one comment per PR, updated in place on later runs).

This repo is early-stage but includes a packaged console script (`ci-hunter`) and a Python-level entrypoint.

## Requirements

- Python 3.11+

## Install

Create a virtual environment and install dev deps:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip install --no-deps --no-build-isolation -e .
```

`requirements-dev.txt` locks runtime, development, and build dependencies with
distribution hashes across platforms. Install it before the editable project so
the build uses the locked setuptools and wheel versions.

To refresh the lock after editing `pyproject.toml`, use
[uv](https://docs.astral.sh/uv/):

```bash
uv pip compile pyproject.toml --extra dev --universal --python-version 3.11 --generate-hashes --upgrade --output-file requirements-dev.txt
```

Commit `pyproject.toml` and the refreshed lock together, then run the unit tests
and PostgreSQL integration test below. CI tests Python 3.11 and 3.14; Dependabot
checks Python packages and GitHub Actions weekly.

## Database backends

`Storage` supports:
- SQLite paths, `:memory:`, and `sqlite:///:memory:` (default local/dev)
- PostgreSQL URLs (for example `postgresql://user:pass@localhost:5432/ci_hunter`)

Migration scaffold is included via Alembic:

```bash
alembic upgrade head
```

Alembic URLs using `postgresql://...` are normalized to `postgresql+psycopg://...`
at migration runtime, so the configured `psycopg` driver is used.

For PostgreSQL deployments, run migrations before starting app flows that write/read storage.
Runtime storage does not auto-create PostgreSQL tables.

Local Postgres profile (for integration testing):

```bash
docker compose -f docker-compose.postgres.yml up -d
export CI_HUNTER_POSTGRES_TEST_URL=postgresql://postgres:postgres@127.0.0.1:5433/ci_hunter_test
CI_HUNTER_ALEMBIC_URL="$CI_HUNTER_POSTGRES_TEST_URL" alembic upgrade head
pytest -q tests/integration/test_postgres_integration.py
docker compose -f docker-compose.postgres.yml down
```

## What is analysed

- Only **completed** runs are fetched (the most recent 200 by default, see
  `GitHubActionsClient.list_workflow_runs(max_runs=...)`).
- Run-duration baselines use **successful** runs only and are computed **per workflow**,
  measured from `run_started_at` so time spent queued for a runner does not count.
  When a repo has several workflows, metrics are prefixed with the workflow name.
- Step/test durations are only downloaded for successful runs; test outcomes are
  downloaded for every completed run (flaky detection needs the failures).
- The default database is `ci_hunter.db` in the working directory, so history
  accumulates across invocations and already-stored runs are not downloaded again.
  Use `--db :memory:` for a throwaway run. On ephemeral CI runners, persist the file
  (cache/artifact) or point `--db` at PostgreSQL, otherwise step/test analysis only sees
  the last `--timings-run-limit` (default 10) runs.
- Log and artifact downloads are capped (50 MiB per download, 200 MiB uncompressed,
  5000 zip entries) and JUnit XML is parsed with `defusedxml`.
- GitHub rate limits (`429`, and `403` with `Retry-After`/`X-RateLimit-Remaining: 0`) are
  retried when the wait is at most 60 s; longer waits fail fast.

## Quick usage (current API)

```python
import os

from ci_hunter.analyze import analyze_repo_runs
from ci_hunter.cli import DEFAULT_MIN_DELTA_PCT
from ci_hunter.github.auth import GitHubAppAuth
from ci_hunter.github.client import GitHubActionsClient
from ci_hunter.storage import Storage, StorageConfig

auth = GitHubAppAuth(
    app_id=os.environ["GITHUB_APP_ID"],
    installation_id=os.environ["GITHUB_INSTALLATION_ID"],
    private_key_pem=os.environ["GITHUB_PRIVATE_KEY_PEM"],
)
token = auth.get_installation_token().token
client = GitHubActionsClient(token=token)
runs = client.list_workflow_runs("owner/repo")

storage = Storage(StorageConfig(database_url=":memory:"))
storage.save_workflow_runs("owner/repo", runs)

result = analyze_repo_runs(
    storage,
    "owner/repo",
    min_delta_pct=DEFAULT_MIN_DELTA_PCT,
)
print(result)
```

## CLI

The console script is installed as `ci-hunter` and wraps `ci_hunter.cli.main`. It supports:

- `--repo` (required)
- `--pr-number` (required unless `--dry-run` is set)
- `--min-delta-pct`
- `--baseline-strategy`
- `--db`
- `--timings-run-limit`
- `--min-history`
- `--history-window`
  - applies to run/step/test regression baselines, step/test change-point analysis window, and flaky-test analysis window
- `--change-point-window` (runs per comparison window, default `3`) and `--change-point-min-delta-pct` (defaults to `--min-delta-pct`)
- `--commit` or `--branch` (for PR inference when `--pr-number` is omitted)
- `--config` (YAML config file)
- `--format {md,json}`
- `--dry-run`
- `--output-file`
- `--no-comment`

Additional console scripts:
- `ci-hunter-webhook` (local webhook payload runner)
- `ci-hunter-webhook-listener` (HTTP webhook listener that enqueues JSONL jobs)
- `ci-hunter-scheduler` (append jobs to a JSONL queue file)
- `ci-hunter-worker` (process jobs from a JSONL queue file)

Examples:

```bash
# Dry-run to stdout
ci-hunter --repo owner/repo --dry-run --format md

# Post a PR comment
ci-hunter --repo owner/repo --pr-number 123 --format md
```

Python-level invocation remains available:

```python
from ci_hunter.cli import main

main(["--repo", "owner/repo", "--dry-run", "--format", "md"])
```

## Webhooks (local testing)

You can run the webhook pipeline locally by passing a GitHub-style payload file into
the CLI bridge. You can also run a local HTTP listener that enqueues jobs into
the JSONL queue used by `ci-hunter-worker`.

```bash
python -m ci_hunter.webhook_cmd \
  --event pull_request \
  --payload-file payload.json \
  --dry-run
```

```bash
ci-hunter-webhook-listener \
  --queue-file queue.jsonl \
  --host 127.0.0.1 \
  --port 8000
```

Or process a single request and exit:

```bash
ci-hunter-webhook-listener \
  --queue-file queue.jsonl \
  --once
```

Listener defaults:
- `--host` defaults to `127.0.0.1` (or `CI_HUNTER_WEBHOOK_HOST`).
- `--port` defaults to `8000` (or `CI_HUNTER_WEBHOOK_PORT`).
- `--port` must be in range `1..65535`.
- Request hardening env vars:
  - `CI_HUNTER_WEBHOOK_SECRET` enables GitHub `X-Hub-Signature-256` validation.
  - `CI_HUNTER_WEBHOOK_AUTH_TOKEN` requires `X-CI-HUNTER-TOKEN` header match.
  - `CI_HUNTER_WEBHOOK_MAX_BODY_BYTES` caps request size (default `1048576`).
  - If neither `CI_HUNTER_WEBHOOK_SECRET` nor `CI_HUNTER_WEBHOOK_AUTH_TOKEN` is set the listener starts, but prints a warning: anyone who can reach the port can enqueue jobs. Always set at least one outside local testing.
  - The listener is a small threaded stdlib server with a 10 s per-connection timeout and no TLS. Run it behind a reverse proxy; do not expose it to the internet directly.
  - Payloads whose `repository.full_name` is not a plain `owner/name` or whose commit SHA is not hex are ignored.
- Rejection behavior:
  - invalid/missing auth or signature returns `401`.
  - oversized request body returns `413`.
  - unsupported `Transfer-Encoding` returns `400`.
  - missing/invalid `Content-Length` on POST returns `411`.
  - when `Content-Length` exceeds the configured limit, the listener rejects early without dispatching to the webhook handler.
- Observability:
  - listener emits structured request logs with `method`, `status`, `outcome`, `reason`, and per-reason `reject_count`.
  - listener emits a summary line on shutdown with total/accepted/rejected counters.

Minimal `payload.json` example:

```json
{
  "action": "opened",
  "repository": {"full_name": "owner/repo"},
  "pull_request": {
    "number": 123,
    "head": {"sha": "abc123", "ref": "feature-branch"}
  }
}
```

## Queue/Worker (local flow)

There is now an in-process queue/worker path you can use in code to simulate a
future webhook + worker architecture without running any server:

```python
from ci_hunter.cli import main as cli_main
from ci_hunter.github.webhook_queue_worker import process_webhook_event_via_queue
from ci_hunter.queue import InMemoryJobQueue
from ci_hunter.worker import Worker

queue = InMemoryJobQueue()
worker = Worker(queue=queue, cli_main=cli_main)

handled, processed = process_webhook_event_via_queue(
    "pull_request",
    payload,  # GitHub-style dict payload
    queue=queue,
    worker=worker,
)
```

## Scheduler (local queue file)

There is a simple scheduler CLI that appends jobs to a JSONL file. This is a
stand-in for a future persistent queue:

```bash
python -m ci_hunter.scheduler_cmd \
  --repo owner/repo \
  --pr-number 123 \
  --queue-file queue.jsonl
```

## Worker (local queue file)

The worker CLI consumes jobs from the JSONL queue file and calls the main CLI
for each job. You can limit how many jobs it processes per run:

```bash
python -m ci_hunter.worker_cmd \
  --queue-file queue.jsonl \
  --max-jobs 5
```

Loop mode (for polling):

```bash
python -m ci_hunter.worker_cmd \
  --queue-file queue.jsonl \
  --loop \
  --max-loops 10 \
  --sleep-seconds 2
```

The worker claims jobs under the queue lock, runs them **without** holding the lock
(so the webhook listener can keep enqueueing), then settles the result:

- a failed job (non-zero exit or exception) is re-queued at the back with an `attempts` counter;
- after `--max-attempts` (default `3`) it is moved to `<queue-file>.dead` instead of blocking the queue;
- delivery is at-most-once per claim: if the worker process is killed mid-job, that job is not retried.

Note: queue file access uses best-effort OS-specific file locks (fcntl on Unix, msvcrt on Windows).

## Tests

```bash
ruff check .
mypy
```

CI runs both before the tests.

```bash
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip install --no-deps --no-build-isolation -e .
python -m pytest -q
```

## License

MIT, see `LICENSE`.

## Docs

- Architecture guide: `docs/ARCHITECTURE.md`
- Planned work: `docs/ROADMAP.md`
- Config notes: `docs/CONFIG.md`
- Queue schema: `docs/QUEUE.md`
