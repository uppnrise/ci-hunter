from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TextIO

from ci_hunter.cli import main as cli_main
from ci_hunter.file_lock import locked_file
from ci_hunter.queue import AnalysisJob
from ci_hunter.validation import is_valid_commit, is_valid_repo

DEFAULT_MAX_ATTEMPTS = 3
DEAD_LETTER_SUFFIX = ".dead"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ci-hunter-worker")
    parser.add_argument("--queue-file", required=True)
    parser.add_argument("--max-jobs", type=_positive_int, default=1)
    parser.add_argument("--max-attempts", type=_positive_int, default=DEFAULT_MAX_ATTEMPTS)
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--max-loops", type=_positive_int, default=1)
    parser.add_argument("--sleep-seconds", type=_positive_float, default=1.0)
    return parser


def main(
    argv: list[str] | None = None,
    *,
    cli_entry: Callable[[list[str]], int] = cli_main,
    out: TextIO | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    args = _build_parser().parse_args(argv)
    out = out or sys.stdout
    path = Path(args.queue_file)
    loops = args.max_loops if args.loop else 1
    exit_code = 0
    for index in range(loops):
        exit_code, remaining = _process_once(
            path,
            max_jobs=args.max_jobs,
            max_attempts=args.max_attempts,
            cli_entry=cli_entry,
            out=out,
        )
        if exit_code != 0:
            break
        if index < loops - 1 and remaining == 0:
            sleep(args.sleep_seconds)
    return exit_code


def _process_once(
    path: Path,
    *,
    max_jobs: int,
    max_attempts: int,
    cli_entry: Callable[[list[str]], int],
    out: TextIO,
) -> tuple[int, int]:
    """Claim up to ``max_jobs``, run them *without* holding the queue lock, then settle.

    The lock is only held while reading/rewriting the file, never during the (slow,
    networked) analysis, so the webhook listener can keep enqueueing meanwhile.
    A failed job is re-queued at the back with ``attempts`` incremented, and moved to
    ``<queue>.dead`` once it has failed ``max_attempts`` times so it cannot block the
    queue forever. Delivery is at-most-once per claim: if the process is killed
    mid-job, that job is not retried.
    """
    claimed, remaining = _claim_jobs(path, max_jobs, out)
    if not claimed:
        out.write(f"{path.name}: no jobs found\n")
        return 0, 0

    exit_code = 0
    failed: list[AnalysisJob] = []
    for job in claimed:
        code = _run_job(job, cli_entry, out)
        if code != 0:
            exit_code = code
            failed.append(job)

    requeue: list[AnalysisJob] = []
    dead: list[AnalysisJob] = []
    for job in failed:
        retried = AnalysisJob(
            repo=job.repo,
            pr_number=job.pr_number,
            commit=job.commit,
            branch=job.branch,
            attempts=job.attempts + 1,
        )
        (dead if retried.attempts >= max_attempts else requeue).append(retried)
    if requeue or dead:
        _settle_failed_jobs(path, requeue, dead, out)
    return exit_code, remaining + len(requeue)


def _run_job(
    job: AnalysisJob,
    cli_entry: Callable[[list[str]], int],
    out: TextIO,
) -> int:
    cli_argv = ["--repo", job.repo, "--pr-number", str(job.pr_number)]
    if job.commit:
        cli_argv.extend(["--commit", job.commit])
    if job.branch:
        cli_argv.extend(["--branch", job.branch])
    try:
        return cli_entry(cli_argv)
    except Exception as exc:  # noqa: BLE001 - one bad job must not kill the worker
        out.write(f"{job.repo}#{job.pr_number}: job failed: {type(exc).__name__}: {exc}\n")
        return 1


def _claim_jobs(path: Path, max_jobs: int, out: TextIO) -> tuple[list[AnalysisJob], int]:
    with locked_file(path, "a+") as handle:
        handle.seek(0)
        jobs = _load_jobs_from_content(handle.read(), path.name, out=out)
        claimed = jobs[:max_jobs]
        rest = jobs[max_jobs:]
        handle.seek(0)
        handle.truncate()
        handle.write(_render_jobs(rest))
    return claimed, len(rest)


def _settle_failed_jobs(
    path: Path,
    requeue: list[AnalysisJob],
    dead: list[AnalysisJob],
    out: TextIO,
) -> None:
    if requeue:
        with locked_file(path, "a") as handle:
            handle.write(_render_jobs(requeue))
    if dead:
        dead_path = path.with_name(path.name + DEAD_LETTER_SUFFIX)
        with locked_file(dead_path, "a") as handle:
            handle.write(_render_jobs(dead))
        for job in dead:
            out.write(
                f"{job.repo}#{job.pr_number}: giving up after {job.attempts} attempts; "
                f"moved to {dead_path.name}\n"
            )


def _load_jobs_from_content(content: str, path_name: str, *, out: TextIO) -> list[AnalysisJob]:
    jobs: list[AnalysisJob] = []
    for line_number, line in enumerate(content.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            out.write(f"{path_name}:{line_number}: skipping invalid queue line\n")
            continue
        if not _has_required_fields(payload):
            out.write(f"{path_name}:{line_number}: skipping queue line missing required fields\n")
            continue
        jobs.append(
            AnalysisJob(
                repo=payload["repo"],
                pr_number=payload["pr_number"],
                commit=payload.get("commit"),
                branch=payload.get("branch"),
                attempts=_attempts(payload),
            )
        )
    return jobs


def _render_jobs(jobs: Iterable[AnalysisJob]) -> str:
    lines = []
    for job in jobs:
        payload: dict[str, object] = {
            "repo": job.repo,
            "pr_number": job.pr_number,
            "commit": job.commit,
            "branch": job.branch,
        }
        if job.attempts:
            payload["attempts"] = job.attempts
        lines.append(json.dumps(payload, separators=(",", ":")))
    content = "\n".join(lines)
    if content:
        content += "\n"
    return content


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("value must be a positive integer")
    return number


def _positive_float(value: str) -> float:
    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("sleep-seconds must be positive")
    return number


def _attempts(payload: dict) -> int:
    value = payload.get("attempts", 0)
    return value if isinstance(value, int) and value > 0 else 0


def _has_required_fields(payload: object) -> bool:
    if not isinstance(payload, dict):
        return False
    pr_number = payload.get("pr_number")
    commit = payload.get("commit")
    branch = payload.get("branch")
    return (
        is_valid_repo(payload.get("repo"))
        and isinstance(pr_number, int)
        and not isinstance(pr_number, bool)
        and pr_number > 0
        and (commit is None or is_valid_commit(commit))
        and (branch is None or isinstance(branch, str))
    )
