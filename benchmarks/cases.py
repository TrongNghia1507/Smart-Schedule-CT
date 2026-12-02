"""Deterministic weekly planner workloads and small cases with known optima."""

from dataclasses import dataclass
from random import Random

from conflict_resolver.models import ConflictContext, FixedTask, Interval, Task, WEEK

DAY = WEEK // 7


@dataclass(frozen=True)
class Case:
    name: str
    group: str
    context: ConflictContext
    expected_ids: tuple[str, ...] | None = None


def task(task_id, minutes, deadline, *, earliest=480, low=None, high=None,
         buffer=0, mandatory=True, importance=2):
    return Task(
        id=task_id, name=task_id, mandatory=mandatory, importance=importance,
        remaining_min=minutes, earliest_start=earliest, deadline=deadline,
        chunk_min=minutes if low is None else low, chunk_max=minutes if high is None else high,
        buffer_min=buffer,
    )


def case(name, group, tasks, windows, *, blocked=(), now=0, expected=None):
    context = ConflictContext(
        conflict_id=name, schedule_version=0, now_minute=now, target_task_id=tasks[0].id,
        tasks=tasks, active_windows=[Interval(start=start, end=end) for start, end in windows],
        fixed_tasks=[
            FixedTask(id=f"fixed-{i}", name=f"Fixed {i}", interval=Interval(start=start, end=end))
            for i, (start, end) in enumerate(blocked)
        ],
    )
    return Case(name, group, context, expected)


def checks():
    return [
        case("greedy-trap", "check", [task("A", 60, 720), task("B", 120, 780)],
             [(480, 600), (660, 720)], expected=("A", "B")),
        case("split-and-buffer", "check",
             [task("A", 100, 630, low=50, high=50, buffer=10),
              task("B", 45, 630, mandatory=False, importance=3)],
             [(480, 630)], blocked=[(540, 570)], expected=("A",)),
        case("minute-grid", "check",
             [task("A", 59, 555, earliest=486, buffer=5),
              task("B", 60, 555, earliest=486, buffer=10, importance=3)],
             [(480, 555)], now=491, expected=("A",)),
    ]


CALENDARS = {
    "open": (1020, [(720, 780)]),
    "fragmented": (900, [(535, 550), (615, 650), (720, 760), (830, 845)]),
    "overloaded": (750, [(540, 570), (660, 690)]),
}


def workload(group, count, seed):
    rng = Random(seed)
    day_end, blocks = CALENDARS[group]
    days = count // 4
    windows = [(day * DAY + 480, day * DAY + day_end) for day in range(days)]
    fixed = [(day * DAY + start, day * DAY + end)
             for day in range(days) for start, end in blocks]

    tasks = []
    for i in range(count):
        release_day = rng.randrange(days)
        due_day = rng.randint(release_day, min(days - 1, release_day + 2))
        if group == "overloaded":
            minutes = rng.choice((60, 75, 90, 105))
        else:
            minutes = rng.choice((30, 45, 60, 75, 90))
        split = minutes >= 60 and i % 3 != 0
        tasks.append(task(
            f"task-{i + 1:02}", minutes, due_day * DAY + day_end - rng.choice((0, 15, 30)),
            earliest=release_day * DAY + 480 + rng.choice((0, 15, 30)),
            low=30 if split else None, high=60 if split else None,
            buffer=rng.choice((0, 5, 10)), mandatory=i % 3 == 0, importance=rng.randint(1, 3),
        ))
    return case(f"{group}-{count}", group, tasks, windows, blocked=fixed)


def default_cases():
    return checks() + [
        workload(group, count, seed=20261202 + 100 * index + count)
        for index, group in enumerate(CALENDARS)
        for count in (8, 16, 24)
    ]
