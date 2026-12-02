"""Compare the production CP-SAT model and SCIP on identical schedule inputs."""

import argparse
import csv
import json
import math
import os
import platform
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter

import ortools

from conflict_resolver.models import ConflictContext
from conflict_resolver.scheduler import CoreScheduler
from scheduling_algorithm.core_algorithm.solve import solve

from .cases import Case, default_cases
from .milp import scip_solver, solve_milp

SOLVERS = ("cp_sat", "milp_scip")
HAS_SCHEDULE = {"OPTIMAL", "FEASIBLE"}


def prepare(case, seconds):
    context = case.context
    core = CoreScheduler(time_limit=seconds)
    config = core._config(core._slot_minutes(context))
    return (
        core._core_tasks(context),
        core._core_fixed(context),
        config,
        [(config.to_slot(start), config.to_slot(end)) for start, end in core._core_free_slots(context)],
    )


def schedule_metrics(case, config, tasks, slots, result):
    """Validate the returned schedule and recompute the same unscaled score for both solvers."""
    if result.status == "UNKNOWN":
        return {}
    if result.status not in HAS_SCHEDULE:
        raise RuntimeError(f"{case.name}: unexpected solver status {result.status}; the empty schedule is feasible")

    by_id = {task.id: task for task in tasks}
    busy = []
    scheduled_minutes = 0
    for task_id, pieces in result.chunks.items():
        task = by_id[task_id]
        release = config.to_slot(task.earliest_start)
        deadline = config.to_slot(task.deadline)
        duration = config.to_slot(task.duration)
        buffer = config.to_slot(task.buffer_min)
        if not pieces or sum(end - start for start, end in pieces) != duration:
            raise ValueError(f"{case.name}: task {task.name} has incomplete duration")

        minimum = config.to_slot(task.min_chunk)
        maximum = config.to_slot(task.max_chunk)
        for start, end in pieces:
            occupied_end = end + buffer
            if (not minimum <= end - start <= maximum
                    or start < release or occupied_end > deadline
                    or start // config.slots_per_day != (end - 1) // config.slots_per_day
                    or not any(left <= start and occupied_end <= right for left, right in slots)):
                raise ValueError(f"{case.name}: invalid interval for {task.name} at {start}–{end}")
            busy.append((start, occupied_end))
        scheduled_minutes += task.duration

    busy.sort()
    if any(end > following_start for (_, end), (following_start, _) in zip(busy, busy[1:])):
        raise ValueError(f"{case.name}: overlapping work or buffer")

    selected = [by_id[task_id] for task_id in result.chunks]
    score = sum(task.priority for task in selected)
    expected = case.expected_ids
    selected_ids = {case.context.tasks[task.id].id for task in selected}
    if expected is not None and (result.status != "OPTIMAL" or selected_ids != set(expected)):
        raise ValueError(f"{case.name}: expected a proven optimum with {expected}; got {result.status} {selected_ids}")

    return {
        "priority_score": score,
        "scheduled_tasks": len(selected),
        "scheduled_minutes": scheduled_minutes,
        "scheduled_mandatory": sum(case.context.tasks[task.id].mandatory for task in selected),
        "task_coverage": len(selected) / len(tasks),
        "minute_coverage": scheduled_minutes / sum(task.duration for task in tasks),
    }


def measure(case, solver, trial, problem):
    tasks, fixed, config, slots = problem
    started = perf_counter()
    if solver == "cp_sat":
        result = solve(tasks, fixed, config)
    else:
        result = solve_milp(tasks, config, slots)
    wall = perf_counter() - started

    metrics = schedule_metrics(case, config, tasks, slots, result)
    if case.expected_ids is not None and not metrics:
        raise ValueError(f"{case.name}: {solver} did not solve the known case. Increase --seconds.")
    return {
        "case": case.name, "group": case.group, "tasks": len(tasks),
        "mandatory_tasks": sum(task.mandatory for task in case.context.tasks),
        "slot_minutes": config.slot_minutes, "trial": trial, "solver": solver,
        "status": result.status, "wall_seconds": wall, "solve_seconds": result.solve_time,
        "priority_score": None, "scheduled_tasks": None, "scheduled_minutes": None,
        "scheduled_mandatory": None, "task_coverage": None, "minute_coverage": None,
        **metrics,
    }


def checked_scores(case, rows):
    scores = [row["priority_score"] for row in rows if row["priority_score"] is not None]
    best = max(scores, default=None)
    if any(row["status"] == "OPTIMAL" and row["priority_score"] != best for row in rows):
        raise ValueError(f"{case.name}: a feasible score exceeds a solver's claimed optimum")
    for row in rows:
        score = row["priority_score"]
        row["gap_to_best_observed"] = (best - score) / max(1, abs(best)) if score is not None else None
    return best


def median_present(rows, key):
    values = [row[key] for row in rows if row[key] is not None]
    return median(values) if values else None


def summarize(rows):
    first = rows[0]
    statuses = Counter(row["status"] for row in rows)
    return {
        "case": first["case"], "group": first["group"], "tasks": first["tasks"], "solver": first["solver"],
        "runs": len(rows), "feasible_runs": sum(statuses[status] for status in HAS_SCHEDULE),
        "optimal_runs": statuses["OPTIMAL"], "unknown_runs": statuses["UNKNOWN"],
        **{f"median_{key}": median_present(rows, key) for key in (
            "wall_seconds", "solve_seconds", "priority_score", "task_coverage", "minute_coverage",
            "scheduled_mandatory", "gap_to_best_observed",
        )},
    }


def compare(case, rows, best):
    indexed = {(row["trial"], row["solver"]): row for row in rows}
    trials = sorted({row["trial"] for row in rows})
    outcomes = Counter()
    speedups = []
    proven_speedups = []
    for trial in trials:
        cp, mip = (indexed[trial, solver] for solver in SOLVERS)
        a, b = cp["priority_score"], mip["priority_score"]
        if a is None or b is None:
            outcomes["missing_solution"] += 1
        elif a > b:
            outcomes["cp_sat_higher_score"] += 1
        elif b > a:
            outcomes["milp_higher_score"] += 1
        else:
            outcomes["equal_score"] += 1
            speedup = mip["wall_seconds"] / cp["wall_seconds"]
            speedups.append(speedup)
            if cp["status"] == mip["status"] == "OPTIMAL":
                proven_speedups.append(speedup)

    return {
        "case": case.name, "group": case.group, "tasks": len(case.context.tasks), "pairs": len(trials),
        "best_observed_score": best,
        "cp_sat_higher_score": outcomes["cp_sat_higher_score"],
        "milp_higher_score": outcomes["milp_higher_score"],
        "equal_score": outcomes["equal_score"],
        "missing_solution": outcomes["missing_solution"],
        "both_optimal": len(proven_speedups),
        "median_equal_score_speedup_milp_over_cp_sat": median(speedups) if speedups else None,
        "median_both_optimal_speedup_milp_over_cp_sat": median(proven_speedups) if proven_speedups else None,
    }


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_inputs(path):
    return [
        Case(item["name"], item["group"], ConflictContext.model_validate(item["context"]),
             tuple(item["expected_ids"]) if item.get("expected_ids") is not None else None)
        for item in json.loads(path.read_text(encoding="utf-8"))
    ]


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=3.0, help="solve budget for each run (default: 3 s)")
    parser.add_argument("--repeats", type=int, default=3, help="runs per case and solver (default: 3)")
    parser.add_argument("--case", action="append", help="select one or more case names; omit to run all")
    parser.add_argument("--inputs", type=Path, help="replay an inputs.json previously emitted by the benchmark")
    parser.add_argument("--out", type=Path, required=True, help="directory for CSV and JSON results")
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds < 0.001 or args.repeats < 1:
        parser.error("--seconds must be finite and at least 0.001, and --repeats must be positive")

    seconds = round(args.seconds * 1000) / 1000
    cases = read_inputs(args.inputs) if args.inputs else default_cases()
    names = {case.name for case in cases}
    if not cases or len(names) != len(cases):
        parser.error("benchmarks need at least one case and unique case names")
    if args.case:
        unknown = set(args.case) - names
        if unknown:
            parser.error(f"unknown cases: {', '.join(sorted(unknown))}; available: {', '.join(sorted(names))}")
        cases = [case for case in cases if case.name in args.case]

    os.environ["CPSAT_WORKERS"] = "1"
    scip_version = scip_solver().SolverVersion()
    warmup = default_cases()[0]
    warm_problem = prepare(warmup, 3.0)
    for solver in SOLVERS:
        measure(warmup, solver, 0, warm_problem)

    all_rows, summaries, comparisons = [], [], []
    for index, case in enumerate(cases):
        problem = prepare(case, seconds)
        rows = []
        for trial in range(1, args.repeats + 1):
            order = SOLVERS if (index + trial) % 2 else SOLVERS[::-1]
            rows.extend(measure(case, solver, trial, problem) for solver in order)
        best = checked_scores(case, rows)
        comparisons.append(compare(case, rows, best))
        summaries.extend(summarize([row for row in rows if row["solver"] == solver]) for solver in SOLVERS)
        all_rows.extend(rows)
        print(f"{case.name:>17}  tasks={len(case.context.tasks):>2}  best score={best}", flush=True)

    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "runs.csv", all_rows)
    write_csv(args.out / "summary.csv", summaries)
    write_csv(args.out / "comparison.csv", comparisons)
    write_json(args.out / "inputs.json", [
        {"name": case.name, "group": case.group, "expected_ids": case.expected_ids,
         "context": case.context.model_dump(mode="json")}
        for case in cases
    ])
    write_json(args.out / "metadata.json", {
        "ortools": ortools.__version__, "scip": scip_version, "python": platform.python_version(),
        "system": platform.platform(), "architecture": platform.machine(),
        "logical_cpus": os.cpu_count(), "solver_threads": 1, "solve_limit_seconds": seconds,
        "repeats": args.repeats, "suite_cases": len(cases),
    })
    print(f"Saved {len(all_rows)} runs to {args.out}")


if __name__ == "__main__":
    main()
