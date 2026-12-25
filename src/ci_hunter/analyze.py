from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from ci_hunter.detection import (
    BASELINE_STRATEGY_MEAN,
    BASELINE_STRATEGY_MEDIAN,
    BASELINE_STRATEGY_TRIMMED_MEAN,
    REASON_INSUFFICIENT_HISTORY,
    ChangePoint,
    DetectionResult,
    Flake,
    Regression,
    detect_run_duration_change_points,
    detect_run_duration_regressions,
    detect_test_flakes,
)
from ci_hunter.github.client import WorkflowRun
from ci_hunter.storage import Storage
from ci_hunter.time_utils import parse_iso_datetime


@dataclass(frozen=True)
class AnalysisResult:
    repo: str
    regressions: list[Regression]
    reason: str | None
    step_regressions: list[Regression]
    test_regressions: list[Regression]
    step_reason: str | None
    test_reason: str | None
    step_timings_attempted: int | None
    step_timings_failed: int | None
    test_timings_attempted: int | None
    test_timings_failed: int | None
    step_change_points: list[ChangePoint] = field(default_factory=list)
    test_change_points: list[ChangePoint] = field(default_factory=list)
    flakes: list[Flake] = field(default_factory=list)


DEFAULT_CHANGE_POINT_WINDOW = 3
STATUS_COMPLETED = "completed"
CONCLUSION_SUCCESS = "success"


def analyze_repo_runs(
    storage: Storage,
    repo: str,
    *,
    min_delta_pct: float,
    baseline_strategy: str = BASELINE_STRATEGY_MEDIAN,
    min_history: int = 1,
    history_window: int | None = None,
    change_point_window: int = DEFAULT_CHANGE_POINT_WINDOW,
    change_point_min_delta_pct: float | None = None,
) -> AnalysisResult:
    """Detect regressions, change points and flaky tests from stored history.

    Duration baselines only use runs that completed successfully (queued, running,
    failed and cancelled runs would skew them) and are computed per workflow, because
    different workflows have unrelated durations. Flaky-test detection keeps failed
    runs, since that is where the failures are.
    """
    _validate_baseline_strategy(baseline_strategy)
    if change_point_window < 1:
        raise ValueError("change_point_window must be >= 1")
    if change_point_min_delta_pct is None:
        change_point_min_delta_pct = min_delta_pct

    runs = storage.list_workflow_runs(repo)
    completed = [run for run in runs if _is_completed(run)]
    if any(run.workflow_id is not None for run in completed):
        # Rows stored before workflow metadata existed cannot be attributed to a workflow;
        # keeping them would look like an extra workflow and split every baseline.
        completed = [run for run in completed if run.workflow_id is not None]
    successful = [run for run in completed if _is_successful(run)]
    multi_workflow = len({run.workflow_id for run in completed}) > 1
    successful_ids = {run.id for run in successful}
    completed_ids = {run.id for run in completed}

    detection = _detect_run_regressions_per_workflow(
        successful,
        multi_workflow=multi_workflow,
        min_delta_pct=min_delta_pct,
        baseline_strategy=baseline_strategy,
        min_history=min_history,
        history_window=history_window,
    )
    step_samples = _scope_samples(
        storage.list_step_durations(repo), successful_ids, multi_workflow
    )
    test_samples = _scope_samples(
        storage.list_test_durations(repo), successful_ids, multi_workflow
    )
    test_outcome_samples = _scope_samples(
        storage.list_test_outcomes(repo), completed_ids, multi_workflow
    )
    step_regressions = _detect_named_regressions(
        step_samples,
        min_delta_pct=min_delta_pct,
        baseline_strategy=baseline_strategy,
        min_history=min_history,
        history_window=history_window,
    )
    test_regressions = _detect_named_regressions(
        test_samples,
        min_delta_pct=min_delta_pct,
        baseline_strategy=baseline_strategy,
        min_history=min_history,
        history_window=history_window,
    )
    step_change_points = _detect_named_change_points(
        step_samples,
        min_delta_pct=change_point_min_delta_pct,
        window_size=change_point_window,
        history_window=history_window,
    )
    test_change_points = _detect_named_change_points(
        test_samples,
        min_delta_pct=change_point_min_delta_pct,
        window_size=change_point_window,
        history_window=history_window,
    )
    flakes = detect_test_flakes(
        test_outcome_samples,
        history_window=history_window,
    )
    return AnalysisResult(
        repo=repo,
        regressions=detection.regressions,
        reason=detection.reason,
        step_regressions=step_regressions.regressions,
        test_regressions=test_regressions.regressions,
        step_reason=step_regressions.reason,
        test_reason=test_regressions.reason,
        step_timings_attempted=None,
        step_timings_failed=None,
        test_timings_attempted=None,
        test_timings_failed=None,
        step_change_points=step_change_points,
        test_change_points=test_change_points,
        flakes=flakes,
    )


def _is_completed(run: WorkflowRun) -> bool:
    return run.status in (None, STATUS_COMPLETED)


def _is_successful(run: WorkflowRun) -> bool:
    return run.conclusion in (None, CONCLUSION_SUCCESS)


def _run_duration_seconds(run: WorkflowRun) -> float:
    # run_started_at excludes time spent queued; fall back for rows stored before it existed.
    return _duration_seconds(run.run_started_at or run.created_at, run.updated_at)


def _detect_run_regressions_per_workflow(
    runs: list[WorkflowRun],
    *,
    multi_workflow: bool,
    min_delta_pct: float,
    baseline_strategy: str,
    min_history: int,
    history_window: int | None,
) -> DetectionResult:
    groups: dict[int | None, list[WorkflowRun]] = {}
    for run in runs:
        groups.setdefault(run.workflow_id, []).append(run)
    if not groups:
        return DetectionResult(regressions=[], reason=REASON_INSUFFICIENT_HISTORY)

    regressions: list[Regression] = []
    reasons: set[str | None] = set()
    for workflow_id, group in groups.items():
        group.sort(key=lambda run: (run.created_at, run.run_number))
        result = detect_run_duration_regressions(
            [_run_duration_seconds(run) for run in group],
            min_delta_pct=min_delta_pct,
            baseline_strategy=baseline_strategy,
            min_history=min_history,
            history_window=history_window,
        )
        reasons.add(result.reason)
        label = _workflow_label(group[-1].name, workflow_id) if multi_workflow else None
        for regression in result.regressions:
            if label:
                regression = Regression(
                    metric=f"{label}: {regression.metric}",
                    baseline=regression.baseline,
                    current=regression.current,
                    delta_pct=regression.delta_pct,
                )
            regressions.append(regression)

    if regressions or None in reasons:
        return DetectionResult(regressions=regressions, reason=None)
    if len(reasons) == 1:
        return DetectionResult(regressions=[], reason=next(iter(reasons)))
    return DetectionResult(regressions=[], reason=REASON_INSUFFICIENT_HISTORY)


def _workflow_label(name: str | None, workflow_id: int | None) -> str:
    if name:
        return name
    return f"workflow {workflow_id}" if workflow_id is not None else "workflow"


def _scope_samples(samples: list, allowed_run_ids: set[int], multi_workflow: bool) -> list:
    """Keep samples from allowed runs and, when several workflows exist, namespace names."""
    scoped = []
    for sample in samples:
        if sample.run_id is not None and sample.run_id not in allowed_run_ids:
            continue
        if multi_workflow:
            prefix = _workflow_label(sample.workflow_name, sample.workflow_id)
            if hasattr(sample, "step_name"):
                sample = replace(sample, step_name=f"{prefix}: {sample.step_name}")
            else:
                sample = replace(sample, test_name=f"{prefix}: {sample.test_name}")
        scoped.append(sample)
    return scoped


def _duration_seconds(start: str, end: str) -> float:
    start_dt = parse_iso_datetime(start)
    end_dt = parse_iso_datetime(end)
    return (end_dt - start_dt).total_seconds()


def _validate_baseline_strategy(strategy: str) -> None:
    allowed = {
        BASELINE_STRATEGY_MEDIAN,
        BASELINE_STRATEGY_MEAN,
        BASELINE_STRATEGY_TRIMMED_MEAN,
    }
    if strategy not in allowed:
        raise ValueError(f"Unknown baseline_strategy: {strategy}")


@dataclass(frozen=True)
class _NamedRegressionResult:
    regressions: list[Regression]
    reason: str | None


def _detect_named_regressions(
    samples: list[Any],
    *,
    min_delta_pct: float,
    baseline_strategy: str,
    min_history: int,
    history_window: int | None,
) -> _NamedRegressionResult:
    if not samples:
        return _NamedRegressionResult(regressions=[], reason=REASON_INSUFFICIENT_HISTORY)

    by_name: dict[str, list[tuple[int, float]]] = {}
    for sample in samples:
        run_number = sample.run_number
        name = getattr(sample, "step_name", None)
        if name is None:
            name = sample.test_name
        duration = sample.duration_seconds
        by_name.setdefault(name, []).append((run_number, duration))

    regressions: list[Regression] = []
    for name, entries in by_name.items():
        entries.sort(key=lambda item: item[0])
        durations = [duration for _, duration in entries]
        detection = detect_run_duration_regressions(
            durations,
            min_delta_pct=min_delta_pct,
            baseline_strategy=baseline_strategy,
            min_history=min_history,
            history_window=history_window,
        )
        for regression in detection.regressions:
            regressions.append(
                Regression(
                    metric=name,
                    baseline=regression.baseline,
                    current=regression.current,
                    delta_pct=regression.delta_pct,
                )
            )

    if regressions:
        return _NamedRegressionResult(regressions=regressions, reason=None)
    has_history = False
    for entries in by_name.values():
        baseline_len = len(entries) - 1
        if history_window is not None:
            baseline_len = min(baseline_len, history_window)
        if baseline_len >= min_history:
            has_history = True
            break
    if has_history:
        return _NamedRegressionResult(regressions=[], reason=None)
    return _NamedRegressionResult(regressions=[], reason=REASON_INSUFFICIENT_HISTORY)


def _detect_named_change_points(
    samples: list[Any],
    *,
    min_delta_pct: float,
    window_size: int = DEFAULT_CHANGE_POINT_WINDOW,
    history_window: int | None,
) -> list[ChangePoint]:
    by_name: dict[str, list[tuple[int, float]]] = {}
    for sample in samples:
        run_number = sample.run_number
        name = getattr(sample, "step_name", None)
        if name is None:
            name = sample.test_name
        duration = sample.duration_seconds
        by_name.setdefault(name, []).append((run_number, duration))

    change_points: list[ChangePoint] = []
    for name, entries in by_name.items():
        entries.sort(key=lambda item: item[0])
        durations = [duration for _, duration in entries]
        detected = detect_run_duration_change_points(
            durations,
            min_delta_pct=min_delta_pct,
            window_size=window_size,
            history_window=history_window,
        )
        for point in detected:
            change_points.append(
                ChangePoint(
                    metric=name,
                    baseline=point.baseline,
                    recent=point.recent,
                    delta_pct=point.delta_pct,
                    window_size=point.window_size,
                )
            )
    return change_points
