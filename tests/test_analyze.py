from datetime import UTC

from ci_hunter.analyze import AnalysisResult, analyze_repo_runs
from ci_hunter.detection import BASELINE_STRATEGY_MEDIAN, ChangePoint, Flake
from ci_hunter.github.client import WorkflowRun
from ci_hunter.junit import TEST_OUTCOME_FAILED, TestDuration, TestOutcome
from ci_hunter.steps import StepDuration
from ci_hunter.storage import Storage

REPO = "acme/repo"
MIN_DELTA_PCT = 0.2
RUN_ID_BASELINE = 1
RUN_ID_CURRENT = 2
RUN_NUMBER_BASELINE = 1
RUN_NUMBER_CURRENT = 2
STATUS_COMPLETED = "completed"
CONCLUSION_SUCCESS = "success"
CREATED_AT = "2024-01-01T00:00:00Z"
UPDATED_AT_BASELINE = "2024-01-01T00:00:10Z"
UPDATED_AT_CURRENT = "2024-01-01T00:00:20Z"
HEAD_SHA_BASELINE = "abc123"
HEAD_SHA_CURRENT = "def456"


def test_analyze_repo_runs_detects_regression():
    storage = Storage(":memory:")
    storage.save_workflow_runs(
        REPO,
        [
            WorkflowRun(
                id=RUN_ID_BASELINE,
                run_number=RUN_NUMBER_BASELINE,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_BASELINE,
                head_sha=HEAD_SHA_BASELINE,
            ),
            WorkflowRun(
                id=RUN_ID_CURRENT,
                run_number=RUN_NUMBER_CURRENT,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha=HEAD_SHA_CURRENT,
            ),
        ],
    )

    result = analyze_repo_runs(
        storage,
        REPO,
        min_delta_pct=MIN_DELTA_PCT,
        baseline_strategy=BASELINE_STRATEGY_MEDIAN,
    )

    assert result == AnalysisResult(
        repo=REPO,
        regressions=result.regressions,
        reason=None,
        step_regressions=[],
        test_regressions=[],
        step_reason="insufficient_history",
        test_reason="insufficient_history",
        step_timings_attempted=None,
        step_timings_failed=None,
        test_timings_attempted=None,
        test_timings_failed=None,
    )
    assert len(result.regressions) == 1
    regression = result.regressions[0]
    assert regression.baseline == 10.0
    assert regression.current == 20.0
    assert regression.delta_pct == 1.0


def test_analyze_repo_runs_detects_step_and_test_regressions():
    storage = Storage(":memory:")
    storage.save_workflow_runs(
        REPO,
        [
            WorkflowRun(
                id=RUN_ID_BASELINE,
                run_number=RUN_NUMBER_BASELINE,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_BASELINE,
                head_sha=HEAD_SHA_BASELINE,
            ),
            WorkflowRun(
                id=RUN_ID_CURRENT,
                run_number=RUN_NUMBER_CURRENT,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha=HEAD_SHA_CURRENT,
            ),
        ],
    )
    storage.save_step_durations(
        REPO,
        RUN_ID_BASELINE,
        [StepDuration(name="Checkout", duration_seconds=5.0)],
    )
    storage.save_step_durations(
        REPO,
        RUN_ID_CURRENT,
        [StepDuration(name="Checkout", duration_seconds=10.0)],
    )
    storage.save_test_durations(
        REPO,
        RUN_ID_BASELINE,
        [TestDuration(name="tests.test_alpha", duration_seconds=1.0)],
    )
    storage.save_test_durations(
        REPO,
        RUN_ID_CURRENT,
        [TestDuration(name="tests.test_alpha", duration_seconds=2.0)],
    )

    result = analyze_repo_runs(
        storage,
        REPO,
        min_delta_pct=MIN_DELTA_PCT,
        baseline_strategy=BASELINE_STRATEGY_MEDIAN,
    )

    assert len(result.step_regressions) == 1
    step_regression = result.step_regressions[0]
    assert step_regression.metric == "Checkout"
    assert step_regression.baseline == 5.0
    assert step_regression.current == 10.0

    assert len(result.test_regressions) == 1
    test_regression = result.test_regressions[0]
    assert test_regression.metric == "tests.test_alpha"
    assert test_regression.baseline == 1.0
    assert test_regression.current == 2.0
    assert result.step_timings_attempted is None
    assert result.step_timings_failed is None
    assert result.test_timings_attempted is None
    assert result.test_timings_failed is None


def test_analyze_repo_runs_step_reason_none_when_no_regression():
    storage = Storage(":memory:")
    storage.save_workflow_runs(
        REPO,
        [
            WorkflowRun(
                id=RUN_ID_BASELINE,
                run_number=RUN_NUMBER_BASELINE,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_BASELINE,
                head_sha=HEAD_SHA_BASELINE,
            ),
            WorkflowRun(
                id=RUN_ID_CURRENT,
                run_number=RUN_NUMBER_CURRENT,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha=HEAD_SHA_CURRENT,
            ),
        ],
    )
    storage.save_step_durations(
        REPO,
        RUN_ID_BASELINE,
        [StepDuration(name="Checkout", duration_seconds=5.0)],
    )
    storage.save_step_durations(
        REPO,
        RUN_ID_CURRENT,
        [StepDuration(name="Checkout", duration_seconds=5.4)],
    )

    result = analyze_repo_runs(
        storage,
        REPO,
        min_delta_pct=1.0,
        baseline_strategy=BASELINE_STRATEGY_MEDIAN,
    )

    assert result.step_regressions == []
    assert result.step_reason is None


def test_analyze_repo_runs_detects_flaky_tests():
    storage = Storage(":memory:")
    storage.save_workflow_runs(
        REPO,
        [
            WorkflowRun(
                id=RUN_ID_BASELINE,
                run_number=RUN_NUMBER_BASELINE,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_BASELINE,
                head_sha=HEAD_SHA_BASELINE,
            ),
            WorkflowRun(
                id=RUN_ID_CURRENT,
                run_number=RUN_NUMBER_CURRENT,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha=HEAD_SHA_CURRENT,
            ),
            WorkflowRun(
                id=3,
                run_number=3,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha="ghi789",
            ),
            WorkflowRun(
                id=4,
                run_number=4,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha="jkl012",
            ),
            WorkflowRun(
                id=5,
                run_number=5,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha="mno345",
            ),
        ],
    )
    test_name = "tests.alpha::test_x"
    storage.save_test_outcomes(
        REPO,
        RUN_ID_BASELINE,
        [TestOutcome(name=test_name, outcome=TEST_OUTCOME_FAILED)],
    )
    storage.save_test_outcomes(
        REPO,
        RUN_ID_CURRENT,
        [TestOutcome(name=test_name, outcome="passed")],
    )
    storage.save_test_outcomes(
        REPO,
        3,
        [TestOutcome(name=test_name, outcome=TEST_OUTCOME_FAILED)],
    )
    storage.save_test_outcomes(
        REPO,
        4,
        [TestOutcome(name=test_name, outcome="passed")],
    )
    storage.save_test_outcomes(
        REPO,
        5,
        [TestOutcome(name=test_name, outcome="passed")],
    )

    result = analyze_repo_runs(
        storage,
        REPO,
        min_delta_pct=MIN_DELTA_PCT,
        baseline_strategy=BASELINE_STRATEGY_MEDIAN,
    )

    assert result.flakes == [
        Flake(
            test_name=test_name,
            fail_rate=0.4,
            failures=2,
            total_runs=5,
        )
    ]


def test_analyze_repo_runs_flake_detection_respects_history_window():
    storage = Storage(":memory:")
    test_name = "tests.alpha::test_window"
    runs = []
    for run_id in range(1, 7):
        runs.append(
            WorkflowRun(
                id=run_id,
                run_number=run_id,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha=f"sha-{run_id}",
            )
        )
    storage.save_workflow_runs(REPO, runs)

    outcomes = [
        TEST_OUTCOME_FAILED,
        TEST_OUTCOME_FAILED,
        "passed",
        "passed",
        "passed",
        "passed",
    ]
    for run_id, outcome in enumerate(outcomes, start=1):
        storage.save_test_outcomes(
            REPO,
            run_id,
            [TestOutcome(name=test_name, outcome=outcome)],
        )

    result = analyze_repo_runs(
        storage,
        REPO,
        min_delta_pct=MIN_DELTA_PCT,
        baseline_strategy=BASELINE_STRATEGY_MEDIAN,
        history_window=5,
    )

    assert result.flakes == []


def test_analyze_repo_runs_detects_step_and_test_change_points():
    storage = Storage(":memory:")
    runs = []
    for run_id in range(1, 7):
        runs.append(
            WorkflowRun(
                id=run_id,
                run_number=run_id,
                status=STATUS_COMPLETED,
                conclusion=CONCLUSION_SUCCESS,
                created_at=CREATED_AT,
                updated_at=UPDATED_AT_CURRENT,
                head_sha=f"sha-{run_id}",
            )
        )
    storage.save_workflow_runs(REPO, runs)

    for run_id in range(1, 4):
        storage.save_step_durations(
            REPO,
            run_id,
            [StepDuration(name="Checkout", duration_seconds=10.0)],
        )
        storage.save_test_durations(
            REPO,
            run_id,
            [TestDuration(name="tests.alpha", duration_seconds=2.0)],
        )
    for run_id in range(4, 7):
        storage.save_step_durations(
            REPO,
            run_id,
            [StepDuration(name="Checkout", duration_seconds=20.0)],
        )
        storage.save_test_durations(
            REPO,
            run_id,
            [TestDuration(name="tests.alpha", duration_seconds=4.0)],
        )

    result = analyze_repo_runs(
        storage,
        REPO,
        min_delta_pct=0.5,
        baseline_strategy=BASELINE_STRATEGY_MEDIAN,
    )

    assert result.step_change_points == [
        ChangePoint(
            metric="Checkout",
            baseline=10.0,
            recent=20.0,
            delta_pct=1.0,
            window_size=3,
        )
    ]
    assert result.test_change_points == [
        ChangePoint(
            metric="tests.alpha",
            baseline=2.0,
            recent=4.0,
            delta_pct=1.0,
            window_size=3,
        )
    ]


def _run(run_id, number, *, workflow_id, name, duration, conclusion="success",
         status="completed", day=1, queued=0):
    from datetime import datetime, timedelta

    created = datetime(2026, 1, day, 0, 0, tzinfo=UTC) + timedelta(minutes=number)
    started = created + timedelta(seconds=queued)
    updated = started + timedelta(seconds=duration)
    from ci_hunter.github.client import WorkflowRun

    return WorkflowRun(
        id=run_id,
        run_number=number,
        status=status,
        conclusion=conclusion,
        created_at=created.isoformat().replace("+00:00", "Z"),
        updated_at=updated.isoformat().replace("+00:00", "Z"),
        head_sha="abc",
        workflow_id=workflow_id,
        name=name,
        run_started_at=started.isoformat().replace("+00:00", "Z"),
    )


def test_run_regressions_are_computed_per_workflow():
    from ci_hunter.analyze import analyze_repo_runs
    from ci_hunter.storage import Storage

    storage = Storage(":memory:")
    # "lint" is steady at 120s, "build" is steady at 2400s: mixed together this would
    # look like constant 20x swings, per workflow neither regresses...
    runs = []
    for i in range(1, 6):
        runs.append(_run(i, i, workflow_id=1, name="lint", duration=120))
        runs.append(_run(100 + i, i, workflow_id=2, name="build", duration=2400))
    # ...until build gets 50% slower.
    runs.append(_run(200, 6, workflow_id=2, name="build", duration=3600))
    storage.save_workflow_runs("acme/repo", runs)

    result = analyze_repo_runs(storage, "acme/repo", min_delta_pct=0.2)

    assert [r.metric for r in result.regressions] == ["build: run_duration_seconds"]
    assert result.regressions[0].baseline == 2400
    assert result.regressions[0].current == 3600


def test_run_regressions_ignore_failed_cancelled_and_running_runs():
    from ci_hunter.analyze import analyze_repo_runs
    from ci_hunter.storage import Storage

    storage = Storage(":memory:")
    runs = [_run(i, i, workflow_id=1, name="ci", duration=100) for i in range(1, 5)]
    runs.append(_run(10, 5, workflow_id=1, name="ci", duration=900, conclusion="failure"))
    runs.append(_run(11, 6, workflow_id=1, name="ci", duration=5, conclusion="cancelled"))
    runs.append(_run(12, 7, workflow_id=1, name="ci", duration=1, status="in_progress",
                     conclusion=None))
    storage.save_workflow_runs("acme/repo", runs)

    result = analyze_repo_runs(storage, "acme/repo", min_delta_pct=0.2)

    assert result.regressions == []
    assert result.reason is None


def test_run_duration_excludes_queue_time():
    from ci_hunter.analyze import analyze_repo_runs
    from ci_hunter.storage import Storage

    storage = Storage(":memory:")
    runs = [_run(i, i, workflow_id=1, name="ci", duration=100, queued=0) for i in range(1, 5)]
    # Same execution time as always, but it waited 10 minutes for a runner.
    runs.append(_run(9, 5, workflow_id=1, name="ci", duration=100, queued=600))
    storage.save_workflow_runs("acme/repo", runs)

    result = analyze_repo_runs(storage, "acme/repo", min_delta_pct=0.2)

    assert result.regressions == []


def test_change_point_window_is_configurable():
    from ci_hunter.analyze import analyze_repo_runs
    from ci_hunter.junit import TestDuration
    from ci_hunter.storage import Storage

    storage = Storage(":memory:")
    runs = [_run(i, i, workflow_id=1, name="ci", duration=100) for i in range(1, 9)]
    storage.save_workflow_runs("acme/repo", runs)
    for index, run in enumerate(runs):
        seconds = 10.0 if index < 4 else 20.0
        storage.save_test_durations("acme/repo", run.id, [TestDuration("t::slow", seconds)])

    default = analyze_repo_runs(storage, "acme/repo", min_delta_pct=0.2)
    wide = analyze_repo_runs(
        storage, "acme/repo", min_delta_pct=0.2, change_point_window=4
    )
    strict = analyze_repo_runs(
        storage,
        "acme/repo",
        min_delta_pct=0.2,
        change_point_window=4,
        change_point_min_delta_pct=2.0,
    )

    assert [p.window_size for p in default.test_change_points] == [3]
    assert [p.window_size for p in wide.test_change_points] == [4]
    assert strict.test_change_points == []


def test_flaky_detection_keeps_failed_runs():
    from ci_hunter.analyze import analyze_repo_runs
    from ci_hunter.junit import TestOutcome
    from ci_hunter.storage import Storage

    storage = Storage(":memory:")
    runs = []
    for i in range(1, 11):
        conclusion = "failure" if i % 2 == 0 else "success"
        runs.append(_run(i, i, workflow_id=1, name="ci", duration=100, conclusion=conclusion))
    storage.save_workflow_runs("acme/repo", runs)
    for index, run in enumerate(runs, start=1):
        outcome = "failed" if index % 2 == 0 else "passed"
        storage.save_test_outcomes("acme/repo", run.id, [TestOutcome("t::flaky", outcome)])

    result = analyze_repo_runs(storage, "acme/repo", min_delta_pct=0.2)

    assert [flake.test_name for flake in result.flakes] == ["t::flaky"]
