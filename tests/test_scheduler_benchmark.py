import pytest

from benchmarks.cases import checks, default_cases
from benchmarks.run import SOLVERS, checked_scores, measure, prepare, schedule_metrics
from scheduling_algorithm.core_algorithm.models import SolveResult


@pytest.mark.parametrize("case", checks(), ids=lambda case: case.name)
def test_benchmark_solvers_match_known_optimum(case, monkeypatch):
    monkeypatch.setenv("CPSAT_WORKERS", "1")
    problem = prepare(case, 3)
    rows = [measure(case, solver, 1, problem) for solver in SOLVERS]
    assert checked_scores(case, rows) is not None
    assert all(row["gap_to_best_observed"] == 0 for row in rows)


def test_benchmark_suite_keeps_all_workload_sizes_and_both_slot_sizes():
    cases = default_cases()
    assert len(cases) == 12
    for group in ("open", "fragmented", "overloaded"):
        assert [len(case.context.tasks) for case in cases if case.group == group] == [8, 16, 24]
    assert {prepare(case, 3)[2].slot_minutes for case in cases} == {1, 5}


def test_benchmark_rejects_buffer_overlapping_a_fixed_event():
    case = checks()[1]
    tasks, _, config, free = prepare(case, 3)
    invalid = SolveResult(status="FEASIBLE", chunks={0: [(97, 107), (114, 124)]})
    with pytest.raises(ValueError, match="invalid interval"):
        schedule_metrics(case, config, tasks, free, invalid)
