from __future__ import annotations

import logging
from collections.abc import Callable

from ci_hunter.analyze import DEFAULT_CHANGE_POINT_WINDOW, AnalysisResult, analyze_repo_runs
from ci_hunter.github.auth import GitHubAppAuth
from ci_hunter.github.client import GitHubActionsClient
from ci_hunter.junit import TestDuration, TestOutcome
from ci_hunter.steps import StepDuration
from ci_hunter.storage import Storage

logger = logging.getLogger(__name__)

def fetch_store_analyze(
    *,
    auth: GitHubAppAuth,
    client_factory: Callable[[str], GitHubActionsClient],
    storage: Storage,
    repo: str,
    min_delta_pct: float,
    baseline_strategy: str,
    min_history: int = 1,
    history_window: int | None = None,
    step_fetcher: Callable[..., list[StepDuration]] | None = None,
    test_fetcher: Callable[..., list[TestDuration]] | None = None,
    test_outcome_fetcher: Callable[..., list[TestOutcome]] | None = None,
    timings_run_limit: int | None = None,
    change_point_window: int = DEFAULT_CHANGE_POINT_WINDOW,
    change_point_min_delta_pct: float | None = None,
) -> AnalysisResult:
    installation = auth.get_installation_token()
    client = client_factory(installation.token)
    runs = client.list_workflow_runs(repo)
    storage.save_workflow_runs(repo, runs)
    timing_stats = _TimingStats()
    if step_fetcher or test_fetcher or test_outcome_fetcher:
        timing_stats = _fetch_and_store_timings(
            token=installation.token,
            repo=repo,
            runs=runs,
            storage=storage,
            step_fetcher=step_fetcher,
            test_fetcher=test_fetcher,
            test_outcome_fetcher=test_outcome_fetcher,
            run_limit=timings_run_limit,
        )
    analysis = analyze_repo_runs(
        storage,
        repo,
        min_delta_pct=min_delta_pct,
        baseline_strategy=baseline_strategy,
        min_history=min_history,
        history_window=history_window,
        change_point_window=change_point_window,
        change_point_min_delta_pct=change_point_min_delta_pct,
    )
    return AnalysisResult(
        repo=analysis.repo,
        regressions=analysis.regressions,
        reason=analysis.reason,
        step_regressions=analysis.step_regressions,
        test_regressions=analysis.test_regressions,
        step_reason=analysis.step_reason,
        test_reason=analysis.test_reason,
        step_timings_attempted=timing_stats.step_attempted,
        step_timings_failed=timing_stats.step_failed,
        test_timings_attempted=timing_stats.test_attempted,
        test_timings_failed=timing_stats.test_failed,
        step_change_points=analysis.step_change_points,
        test_change_points=analysis.test_change_points,
        flakes=analysis.flakes,
    )


class _TimingStats:
    def __init__(self) -> None:
        self.step_attempted = 0
        self.step_failed = 0
        self.test_attempted = 0
        self.test_failed = 0


def _fetch_and_store_timings(
    *,
    token: str,
    repo: str,
    runs: list,
    storage: Storage,
    step_fetcher: Callable[..., list[StepDuration]] | None,
    test_fetcher: Callable[..., list[TestDuration]] | None,
    test_outcome_fetcher: Callable[..., list[TestOutcome]] | None,
    run_limit: int | None,
) -> _TimingStats:
    stats = _TimingStats()
    # run_number is per workflow, so order by creation time and apply the limit per
    # workflow; otherwise a busy workflow's runs would crowd out the others.
    runs_sorted = sorted(runs, key=lambda run: (run.created_at, run.run_number))
    if run_limit is not None:
        by_workflow: dict[int | None, list] = {}
        for run in runs_sorted:
            by_workflow.setdefault(getattr(run, "workflow_id", None), []).append(run)
        keep = {run.id for group in by_workflow.values() for run in group[-run_limit:]}
        runs_sorted = [run for run in runs_sorted if run.id in keep]
    # Runs already fetched on a previous invocation (persistent DB) are not downloaded again.
    have_steps = storage.run_ids_with_steps(repo)
    have_tests = storage.run_ids_with_test_durations(repo)
    have_outcomes = storage.run_ids_with_test_outcomes(repo)
    for run in runs_sorted:
        # Duration baselines only use successful runs, so don't download timings for the rest.
        wants_durations = run.conclusion in (None, "success")
        if step_fetcher is not None and wants_durations and run.id not in have_steps:
            stats.step_attempted += 1
            try:
                durations = step_fetcher(token=token, repo=repo, run_id=run.id)
                if durations:
                    storage.save_step_durations(repo, run.id, durations)
                else:
                    stats.step_failed += 1
                    logger.info(
                        "Step timings missing for repo=%s run_id=%s",
                        repo,
                        run.id,
                    )
            except Exception:
                stats.step_failed += 1
                logger.warning(
                    "Step timings fetch failed for repo=%s run_id=%s",
                    repo,
                    run.id,
                    exc_info=True,
                )
        if test_fetcher is not None and wants_durations and run.id not in have_tests:
            stats.test_attempted += 1
            try:
                test_durations = test_fetcher(token=token, repo=repo, run_id=run.id)
                if test_durations:
                    storage.save_test_durations(repo, run.id, test_durations)
                else:
                    stats.test_failed += 1
                    logger.info(
                        "Test timings missing for repo=%s run_id=%s",
                        repo,
                        run.id,
                    )
            except Exception:
                stats.test_failed += 1
                logger.warning(
                    "Test timings fetch failed for repo=%s run_id=%s",
                    repo,
                    run.id,
                    exc_info=True,
                )
        if test_outcome_fetcher is not None and run.id not in have_outcomes:
            try:
                outcomes = test_outcome_fetcher(token=token, repo=repo, run_id=run.id)
                if outcomes:
                    storage.save_test_outcomes(repo, run.id, outcomes)
            except Exception:
                logger.warning(
                    "Test outcomes fetch failed for repo=%s run_id=%s",
                    repo,
                    run.id,
                    exc_info=True,
                )
    return stats
