import io
from pathlib import Path

from ci_hunter.worker_cmd import main


def test_worker_cmd_processes_one_job_and_updates_queue(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        "\n".join(
            [
                '{"repo":"acme/repo","pr_number":1,"commit":"abc","branch":"feature"}',
                '{"repo":"acme/repo","pr_number":2,"commit":null,"branch":null}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    calls: list[list[str]] = []

    def cli_main(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    exit_code = main(
        [
            "--queue-file",
            str(queue_path),
            "--max-jobs",
            "1",
        ],
        cli_entry=cli_main,
    )

    assert exit_code == 0
    assert calls == [
        [
            "--repo",
            "acme/repo",
            "--pr-number",
            "1",
            "--commit",
            "abc",
            "--branch",
            "feature",
        ]
    ]
    remaining = queue_path.read_text(encoding="utf-8").strip().splitlines()
    assert remaining == ['{"repo":"acme/repo","pr_number":2,"commit":null,"branch":null}']


def test_worker_cmd_skips_invalid_json_lines(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        "\n".join(
            [
                '{"repo":"acme/repo","pr_number":1,"commit":"abc","branch":"feature"}',
                "not-json",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    calls: list[list[str]] = []
    output = io.StringIO()

    exit_code = main(
        ["--queue-file", str(queue_path)],
        cli_entry=lambda argv: calls.append(argv) or 0,
        out=output,
    )

    assert exit_code == 0
    assert calls
    assert f"{queue_path.name}:2" in output.getvalue()
    assert "skipping invalid queue line" in output.getvalue()


def test_worker_cmd_reports_when_no_jobs(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    output = io.StringIO()

    exit_code = main(
        ["--queue-file", str(queue_path)],
        cli_entry=lambda _argv: 0,
        out=output,
    )

    assert exit_code == 0
    assert "no jobs found" in output.getvalue()
    assert queue_path.name in output.getvalue()


def test_worker_cmd_skips_jobs_missing_required_fields(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        "\n".join(
            [
                '{"repo":"acme/repo","pr_number":1,"commit":"abc","branch":"feature"}',
                '{"repo":"acme/repo","commit":"abc"}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    output = io.StringIO()
    calls: list[list[str]] = []

    exit_code = main(
        ["--queue-file", str(queue_path)],
        cli_entry=lambda argv: calls.append(argv) or 0,
        out=output,
    )

    assert exit_code == 0
    assert len(calls) == 1
    assert "missing required fields" in output.getvalue()
    assert f"{queue_path.name}:2" in output.getvalue()


def test_worker_cmd_loop_runs_multiple_iterations(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        "\n".join(
            [
                '{"repo":"acme/repo","pr_number":1,"commit":"abc","branch":"feature"}',
                '{"repo":"acme/repo","pr_number":2,"commit":null,"branch":null}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    calls: list[list[str]] = []
    slept: list[float] = []

    def cli_main(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    def sleeper(seconds: float) -> None:
        slept.append(seconds)

    exit_code = main(
        [
            "--queue-file",
            str(queue_path),
            "--max-jobs",
            "1",
            "--loop",
            "--max-loops",
            "2",
            "--sleep-seconds",
            "0.01",
        ],
        cli_entry=cli_main,
        sleep=sleeper,
    )

    assert exit_code == 0
    assert len(calls) == 2
    assert slept == []


def test_worker_cmd_loop_sleeps_only_when_no_jobs(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        '{"repo":"acme/repo","pr_number":1,"commit":"abc","branch":"feature"}\n',
        encoding="utf-8",
    )
    slept: list[float] = []

    def sleeper(seconds: float) -> None:
        slept.append(seconds)

    exit_code = main(
        [
            "--queue-file",
            str(queue_path),
            "--loop",
            "--max-loops",
            "2",
            "--sleep-seconds",
            "0.01",
        ],
        cli_entry=lambda _argv: 0,
        sleep=sleeper,
    )

    assert exit_code == 0
    assert slept == [0.01]


def test_worker_cmd_uses_file_lock(tmp_path, monkeypatch):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        '{"repo":"acme/repo","pr_number":1,"commit":"abc","branch":"feature"}\n',
        encoding="utf-8",
    )
    calls: list[Path] = []

    from contextlib import contextmanager

    import ci_hunter.worker_cmd as worker_cmd

    @contextmanager
    def fake_locked_file(path: Path, mode: str, **_kwargs):
        calls.append(path)
        with open(path, mode, encoding="utf-8") as handle:
            yield handle

    monkeypatch.setattr(worker_cmd, "locked_file", fake_locked_file)

    exit_code = main(
        ["--queue-file", str(queue_path)],
        cli_entry=lambda _argv: 0,
    )

    assert exit_code == 0
    assert calls == [queue_path]


def _job_line(number, attempts=None):
    attempts_part = f',"attempts":{attempts}' if attempts else ""
    return (
        f'{{"repo":"acme/repo","pr_number":{number},"commit":null,"branch":null'
        f"{attempts_part}}}"
    )


def test_worker_cmd_failed_job_is_requeued_behind_other_jobs_with_attempts(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(_job_line(1) + "\n" + _job_line(2) + "\n", encoding="utf-8")

    def cli_main(argv):
        return 1 if argv[argv.index("--pr-number") + 1] == "1" else 0

    exit_code = main(
        ["--queue-file", str(queue_path), "--max-jobs", "2"],
        cli_entry=cli_main,
        out=io.StringIO(),
    )

    assert exit_code == 1
    assert queue_path.read_text(encoding="utf-8").splitlines() == [_job_line(1, attempts=1)]


def test_worker_cmd_requeued_job_goes_behind_jobs_not_yet_claimed(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(_job_line(1) + "\n" + _job_line(2) + "\n", encoding="utf-8")

    exit_code = main(
        ["--queue-file", str(queue_path)], cli_entry=lambda _argv: 1, out=io.StringIO()
    )

    assert exit_code == 1
    assert queue_path.read_text(encoding="utf-8").splitlines() == [
        _job_line(2),
        _job_line(1, attempts=1),
    ]


def test_worker_cmd_moves_job_to_dead_letter_after_max_attempts(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(_job_line(1, attempts=2) + "\n", encoding="utf-8")
    output = io.StringIO()

    exit_code = main(
        ["--queue-file", str(queue_path), "--max-attempts", "3"],
        cli_entry=lambda _argv: 1,
        out=output,
    )

    assert exit_code == 1
    assert queue_path.read_text(encoding="utf-8") == ""
    dead = (tmp_path / "queue.jsonl.dead").read_text(encoding="utf-8").splitlines()
    assert dead == [_job_line(1, attempts=3)]
    assert "giving up after 3 attempts" in output.getvalue()


def test_worker_cmd_exception_in_job_does_not_replay_completed_jobs(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        _job_line(1) + "\n" + _job_line(2) + "\n" + _job_line(3) + "\n", encoding="utf-8"
    )
    calls = []

    def cli_main(argv):
        calls.append(argv[argv.index("--pr-number") + 1])
        if calls[-1] == "2":
            raise RuntimeError("boom")
        return 0

    output = io.StringIO()
    exit_code = main(
        ["--queue-file", str(queue_path), "--max-jobs", "3"], cli_entry=cli_main, out=output
    )

    assert exit_code == 1
    assert calls == ["1", "2", "3"]
    # Jobs 1 and 3 succeeded and are gone; only the failed job 2 is retried later.
    assert queue_path.read_text(encoding="utf-8").splitlines() == [_job_line(2, attempts=1)]
    assert "job failed: RuntimeError: boom" in output.getvalue()


def test_worker_cmd_does_not_hold_queue_lock_while_running_jobs(tmp_path):
    from ci_hunter.job_queue_file import append_job
    from ci_hunter.queue import AnalysisJob

    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(_job_line(1) + "\n", encoding="utf-8")

    def cli_main(_argv):
        # A webhook listener enqueueing mid-analysis must not block or time out.
        append_job(str(queue_path), AnalysisJob("acme/repo", 99, None, None))
        return 0

    exit_code = main(["--queue-file", str(queue_path)], cli_entry=cli_main, out=io.StringIO())

    assert exit_code == 0
    import json

    lines = queue_path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["pr_number"] for line in lines] == [99]


def test_worker_cmd_skips_jobs_with_unsafe_repo_or_commit(tmp_path):
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        "\n".join(
            [
                '{"repo":"../../orgs/x","pr_number":1,"commit":null,"branch":null}',
                '{"repo":"acme/repo","pr_number":2,"commit":"../x","branch":null}',
                '{"repo":"acme/repo","pr_number":0,"commit":null,"branch":null}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    calls = []
    output = io.StringIO()

    main(["--queue-file", str(queue_path)], cli_entry=lambda a: calls.append(a) or 0, out=output)

    assert calls == []
    assert output.getvalue().count("missing required fields") == 3
