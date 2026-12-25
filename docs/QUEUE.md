# Queue File (JSONL) — Schema

The scheduler/worker CLIs use a newline-delimited JSON (JSONL) file as a simple
stand-in for a persistent queue. Each line is one job.

## Required fields

- `repo` (string, `owner/name`; path-like or malformed values are rejected)
- `pr_number` (integer, > 0)

## Optional fields

- `commit` (string or null)
- `branch` (string or null)
- `attempts` (integer, written by the worker after a failed run; absent means 0)

## Example

```json
{"repo":"owner/repo","pr_number":123,"commit":"abc123","branch":"feature-x"}
{"repo":"owner/repo","pr_number":124,"commit":null,"branch":null}
```

## Processing behavior

- `ci-hunter-scheduler` appends one JSON object per line to the queue file.
- `ci-hunter-webhook-listener` appends jobs in the same JSONL format when it
  receives supported pull_request webhook events.
- `ci-hunter-worker` claims up to `--max-jobs` (removing them from the file under the lock),
  runs them with the lock released, then re-queues failures at the back with `attempts + 1`.
  After `--max-attempts` failures (default 3) a job is appended to `<queue-file>.dead`.
  `commit`, when present, must be a hex SHA.
- Invalid JSON lines are skipped with a warning.
- Lines missing required fields are skipped with a warning.
- File locking is best-effort and OS-specific (fcntl on Unix, msvcrt on Windows).
