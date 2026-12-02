"""SCIP MILP for the weekly planner's initial, optional-task schedule."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from time import perf_counter

from ortools.linear_solver import pywraplp

from scheduling_algorithm.core_algorithm.models import Config, SolveResult, Task


@dataclass
class Session:
    used: pywraplp.Variable
    start: pywraplp.Variable
    length: pywraplp.Variable
    occupied_end: pywraplp.LinearExpr
    earliest: int
    latest_occupied_end: int


def scip_solver():
    solver = pywraplp.Solver.CreateSolver("SCIP")
    if solver is None or not solver.SetNumThreads(1):
        raise RuntimeError("Cần bản OR-Tools có SCIP hỗ trợ chạy một luồng.")
    return solver


def eligible_ranges(task, buffer, minimum, cfg, free):
    """The end of work must stay in the start day; its buffer may cross midnight."""
    earliest = cfg.to_slot(task.earliest_start)
    deadline = cfg.to_slot(task.deadline)
    day_slots = cfg.slots_per_day
    for start, end in free:
        left = max(start, earliest)
        right = min(end, deadline) - buffer
        for day in range(left // day_slots, (right - 1) // day_slots + 1):
            first = max(left, day * day_slots)
            last = min(right, (day + 1) * day_slots)
            if first + minimum <= last:
                yield first, last


def add_sessions(solver, cfg, free, task):
    duration = cfg.to_slot(task.duration)
    minimum = cfg.to_slot(task.min_chunk)
    maximum = cfg.to_slot(task.max_chunk)
    buffer = cfg.to_slot(task.buffer_min)
    windows = list(eligible_ranges(task, buffer, minimum, cfg, free))
    selected = solver.BoolVar(f'pick_{task.id}')
    if not windows:
        solver.Add(selected == 0)
        return selected, []

    sessions = []
    earliest = min(left for left, _ in windows)
    latest = max(right for _, right in windows)
    for index in range(duration // minimum):
        tag = f'{task.id}_{index}'
        used = solver.BoolVar(f'use_{tag}')
        start = solver.IntVar(0, latest - minimum, f'start_{tag}')
        length = solver.IntVar(0, maximum, f'len_{tag}')
        assigned = [solver.BoolVar(f'window_{tag}_{i}') for i in range(len(windows))]

        solver.Add(solver.Sum(assigned) == used)
        solver.Add(start >= solver.Sum(left * flag for (left, _), flag in zip(windows, assigned)))
        solver.Add(start + length <= solver.Sum(right * flag for (_, right), flag in zip(windows, assigned)))
        solver.Add(length >= minimum * used)
        solver.Add(length <= maximum * used)
        if sessions:
            previous = sessions[-1]
            solver.Add(used <= previous.used)
            solver.Add(previous.occupied_end <= start + previous.latest_occupied_end * (1 - used))
        else:
            solver.Add(used == selected)

        sessions.append(Session(used, start, length, start + length + buffer * used,
                                earliest, latest + buffer))

    solver.Add(solver.Sum(chunk.length for chunk in sessions) == duration * selected)
    return selected, sessions


def separate(solver, first, second, name):
    if (first.latest_occupied_end <= second.earliest
            or second.latest_occupied_end <= first.earliest):
        return
    before = solver.BoolVar(name)
    solver.Add(before <= first.used)
    solver.Add(before <= second.used)
    solver.Add(first.occupied_end <= second.start + first.latest_occupied_end * (1 - before))
    solver.Add(second.occupied_end <= first.start + second.latest_occupied_end * (1 + before - first.used))


def solve_milp(tasks: list[Task], cfg: Config, free: list[tuple[int, int]]) -> SolveResult:
    solver = scip_solver()
    solver.SetTimeLimit(round(cfg.time_limit * 1000))
    groups = [(task, *add_sessions(solver, cfg, free, task)) for task in tasks]
    for (task_a, _, group_a), (task_b, _, group_b) in combinations(groups, 2):
        for i, chunk_a in enumerate(group_a):
            for j, chunk_b in enumerate(group_b):
                separate(solver, chunk_a, chunk_b, f'before_{task_a.id}_{i}_{task_b.id}_{j}')

    solver.Add(solver.Sum(
        cfg.to_slot(task.duration) * selected
        + cfg.to_slot(task.buffer_min) * solver.Sum(chunk.used for chunk in chunks)
        for task, selected, chunks in groups
    ) <= sum(end - start for start, end in free))
    solver.Maximize(solver.Sum(task.priority * selected for task, selected, _ in groups))

    started = perf_counter()
    status = solver.Solve()
    seconds = perf_counter() - started
    labels = {
        pywraplp.Solver.OPTIMAL: "OPTIMAL",
        pywraplp.Solver.FEASIBLE: "FEASIBLE",
        pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
        pywraplp.Solver.NOT_SOLVED: "UNKNOWN",
    }
    result = SolveResult(labels.get(status, f"SCIP_ERROR_{status}"), solve_time=seconds)
    if status in {pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE}:
        result.objective = solver.Objective().Value()
        for task, selected, chunks in groups:
            if selected.solution_value() > 0.5:
                result.chunks[task.id] = [
                    (round(chunk.start.solution_value()),
                     round(chunk.start.solution_value() + chunk.length.solution_value()))
                    for chunk in chunks if chunk.used.solution_value() > 0.5
                ]
    return result
