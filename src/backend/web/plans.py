from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.state_codec import base_of, blocks_and_events, dump_state, load_planning_session, ui_code
from conflict_resolver.ai.advisor import get_settings
from conflict_resolver.manual_move import move_block, resize_reserve
from conflict_resolver.models import Policy, WEEK
from conflict_resolver.planning import PlanningSession, context_from_snapshot
from conflict_resolver.presentation import describe_changes
from conflict_resolver.schedule_view import build_full_schedule
from schedule_preparation.ui_adapter import snapshot_to_raw
from scheduling_algorithm.core_algorithm.history import build_history_record, number_history_record
from user_portal.metrics import compute_schedule_metrics, schedule_key

from .auth import Session, planner
from .draft import check_revision, export_file, load_draft, require_valid
from .errors import WebError, not_found, stale
from .ratings import claim_rating_prompt, register_rating_schedule
from .storage import database, encode
from . import mysql_sync
router = APIRouter(prefix="/plans", tags=["plans"])
Language = Literal["vi", "en"]


class CreatePlan(BaseModel):
    expected_revision: int = Field(ge=0)
    operation_id: UUID
    earlier: int = Field(default=0, ge=0, le=60)
    later: int = Field(default=0, ge=0, le=60)


class ConflictRequest(BaseModel):
    task_id: str
    expected_version: int = Field(ge=0)


class VersionedOperation(BaseModel):
    expected_version: int = Field(ge=0)
    operation_id: UUID


class ApplyRequest(VersionedOperation):
    task_id: str
    option_id: Literal[1, 2, 3]
    duration: int | None = Field(default=None, ge=1)


class MoveRequest(VersionedOperation):
    kind: Literal["deadline", "fixed"]
    ref_id: str = Field(min_length=1, max_length=100)
    old_start: int = Field(ge=0, lt=WEEK, strict=True)
    new_start: int = Field(ge=0, lt=WEEK, strict=True)


class ReserveRequest(VersionedOperation):
    kind: Literal["prep", "after", "break"]
    ref_id: str = Field(min_length=1, max_length=100)
    old_start: int = Field(ge=0, lt=WEEK, strict=True)
    minutes: int = Field(ge=0, le=90, strict=True)


def stored_plan(conn, user_id, plan_id, *, for_update=False):
    lock = " FOR UPDATE" if for_update and getattr(conn, "is_mysql", False) else ""
    row = conn.execute(f"SELECT * FROM web_plans WHERE user_id=? AND id=?{lock}", (user_id, plan_id)).fetchone()
    if row is None:
        raise not_found()
    return row, json.loads(row["state"])


def require_current(conn, user_id, row, *, for_update=False):
    lock = " FOR UPDATE" if for_update and getattr(conn, "is_mysql", False) else ""
    revision = conn.execute(f"SELECT revision FROM web_drafts WHERE user_id=?{lock}", (user_id,)).fetchone()
    if row["draft_revision"] != (revision["revision"] if revision else 0):
        raise stale()


def verify_version(state, expected):
    if state["context"]["schedule_version"] != expected:
        raise stale()


def cached_operation(conn, user_id, operation_id, kind, request):
    row = conn.execute("SELECT kind,payload FROM web_operations WHERE user_id=? AND operation_id=?",
                       (user_id, str(operation_id))).fetchone()
    if not row:
        return None
    cached = json.loads(row["payload"])
    if row["kind"] != kind or cached["request"] != request:
        raise WebError(409, "OPERATION_REUSED", "Mã thao tác đã được dùng.")
    return cached["result"]


def save_operation(conn, user_id, operation_id, kind, request, result):
    conn.execute("INSERT INTO web_operations VALUES (?,?,?,?)",
                 (user_id, str(operation_id), kind, encode({"request": request, "result": result})))


def plans_for_revision(conn, user_id, revision, *, latest_only=False):
    limit = " LIMIT 1" if latest_only else ""
    return conn.execute(
        """SELECT p.* FROM web_plans p
           LEFT JOIN web_active_plans a ON a.user_id=p.user_id AND a.plan_id=p.id
           WHERE p.user_id=? AND p.draft_revision=?
           ORDER BY (a.plan_id IS NOT NULL) DESC, p.rowid DESC""" + limit, (user_id, revision),
    )


def activate_plan(conn, user_id, operation_id, request, plan_id):
    conn.execute(
        """INSERT INTO web_active_plans(user_id, plan_id) VALUES (?,?)
           ON CONFLICT(user_id) DO UPDATE SET plan_id=excluded.plan_id""", (user_id, plan_id),
    )
    save_operation(conn, user_id, operation_id, "plan", request, plan_id)


def reuse_plan(conn, user_id, draft, data, request):
    prior = cached_operation(conn, user_id, data.operation_id, "plan", request)
    if prior:
        row, state = stored_plan(conn, user_id, prior)
        return prior, row["draft_revision"], state

    check_revision(draft, data.expected_revision)
    for row in plans_for_revision(conn, user_id, draft.revision):
        state = json.loads(row["state"])
        policy = state["context"]["policy"]
        if (policy["max_earlier_minutes"], policy["max_later_minutes"]) != (data.earlier, data.later):
            continue
        # An unresolved run can be retried. A complete plan or an explicit user
        # choice must retain the exact blocks, even if other conflicts remain.
        result = state["result"]
        complete = result["status"] == "FEASIBLE" and not result["unscheduled"]
        if complete or state["applied"] or state.get("manual_adjusted"):
            activate_plan(conn, user_id, data.operation_id, request, row["id"])
            return row["id"], draft.revision, state
    return None


def localized_events(week, entries, windows, state, lang, *, allow_move=False):
    events = []
    for block, event in blocks_and_events(week, entries, windows, {**state, "lang": lang}):
        task_id = ui_code(block.ref_id, state.get("fixed_ui_ids", {}))
        event["extendedProps"] = {"task_id": task_id, "kind": block.kind}
        if block.reserve_kind:
            event["extendedProps"]["reserve_kind"] = block.reserve_kind
            if allow_move:
                event["extendedProps"]["planned_reserve"] = {
                    "kind": block.reserve_kind, "ref_id": block.ref_id,
                    "old_start": block.start if block.session_start is None else block.session_start,
                }
        if allow_move and block.kind in {"deadline", "fixed"}:
            event["editable"] = True
            event["extendedProps"]["planned_move"] = {"kind": block.kind, "ref_id": block.ref_id, "old_start": block.start}
        events.append(event)
    return events


def plan_view(plan_id, revision, state, lang, finalized=False):
    restored = load_planning_session(state)
    result, context = restored.cached_plan, restored.context
    week = date.fromisoformat(state["week_start"])
    entries = build_full_schedule(context, result.chunks)
    names = {task.id: task.name for task in context.tasks}
    reports = {}
    for task_id, (report, _) in restored.reports.items():
        options = []
        for option in report.options:
            options.append({
                "id": option.option_id,
                "available": option.is_available,
                "reason": option.unavailable_reason,
                "descriptions": describe_changes(option, context, state["week_start"]),
                "warnings": option.warnings,
                "minimum": next(task.min_remaining_min for task in context.tasks if task.id == task_id)
                if option.option_id == 2 and option.is_available else None,
                "maximum": option.action_payload.get("new_duration"),
                "explanation": option.ai_description if report.ai_status == "SUCCESS" else None,
                "unplaced": [{"name": names.get(key, key), "minutes": minutes} for key, minutes in option.unplaced.items()],
                "events": localized_events(week, option.full_schedule, option.active_windows, state, lang)
                if option.is_available else [],
            })
        reports[task_id] = {"options": options, "ai_status": report.ai_status}
    key = schedule_key(state["context"], state["result"], state["week_start"])
    origin = datetime.combine(week, time.min)
    metrics = compute_schedule_metrics(state["context"], state["result"], state["applied"])
    finishes = {}
    for chunk in result.chunks:
        finishes[chunk.task_id] = max(finishes.get(chunk.task_id, 0), chunk.end)
    return {
        "id": plan_id, "draft_revision": revision, "version": context.schedule_version, "week_start": week,
        "status": result.status, "optimal": result.proven_optimal, "earlier": context.policy.max_earlier_minutes,
        "later": context.policy.max_later_minutes, "schedule_key": key if finalized else None,
        "manual_adjusted": state.get("manual_adjusted", False),
        "metrics": {name: metrics[name] for name in ("chunks_total", "tasks_fully_placed", "tasks_total",
                                                      "max_day_minutes", "min_slack_min")},
        "events": localized_events(week, entries, context.active_windows, state, lang, allow_move=True),
        "deadline_details": {
            task.id: {"deadline": (origin + timedelta(minutes=task.deadline)).isoformat(timespec="minutes"),
                      "importance": task.importance, "mandatory": task.mandatory, "remaining_min": task.remaining_min,
                      "buffer_min": task.buffer_min,
                      "slack_min": task.deadline - finishes[task.id] if task.id in finishes else None}
            for task in context.tasks
        },
        "unscheduled": [{"id": key, "name": names.get(key, key), "minutes": minutes}
                        for key, minutes in result.unscheduled.items()],
        "reports": reports, "applied": state["applied"],
    }


def present(user_id, plan_id, revision, state, lang):
    key = schedule_key(state["context"], state["result"], state["week_start"])
    with database() as conn:
        finalized = conn.execute(
            "SELECT 1 FROM finalized_schedules WHERE user_id=? AND schedule_key=?", (user_id, key)
        ).fetchone()
    return plan_view(plan_id, revision, state, lang, bool(finalized))


@router.get("/latest")
def latest(lang: Language = "vi", current: Session = Depends(planner)):
    with database() as conn:
        draft = load_draft(conn, current.user.id)
        row = plans_for_revision(conn, current.user.id, draft.revision, latest_only=True).fetchone()
    if row:
        return present(current.user.id, row["id"], row["draft_revision"], json.loads(row["state"]), lang)
    return None


@router.post("", status_code=201)
def create(data: CreatePlan, lang: Language = "vi", current: Session = Depends(planner)):
    user_id = current.user.id
    request = data.model_dump(mode="json")
    with database(write=True) as conn:
        draft = load_draft(conn, user_id, for_update=True)
        existing = reuse_plan(conn, user_id, draft, data, request)
    if existing is not None:
        return present(user_id, *existing, lang)

    require_valid(draft.service.review())
    snapshot = draft.service.confirm()
    contents = snapshot.to_dict()
    _, meta = snapshot_to_raw(snapshot)
    policy = Policy(max_earlier_minutes=data.earlier, max_later_minutes=data.later)
    engine = PlanningSession(context_from_snapshot(snapshot, policy))
    result = engine.plan()
    state = dump_state(engine, result, {
        "week_start": contents["window"]["week_start"],
        "input_snapshot": contents, "deadline_order": contents["deadline_tasks"],
        "fixed_ui_ids": meta.fixed_ui_ids,
        "fixed_colors": {ref: draft.colors[task] for ref, task in meta.fixed_ui_ids.items() if task in draft.colors},
        "applied": [],
    })
    with database(write=True) as conn:
        current_draft = load_draft(conn, user_id, for_update=True)
        # Another tab may have finished or applied a verified plan while CP-SAT ran.
        existing = reuse_plan(conn, user_id, current_draft, data, request)
        if existing is None:
            plan_id = str(uuid4())
            mysql_sched_id = mysql_sync.sync_plan_created(user_id, state)
            if mysql_sched_id is not None:
                state["mysql_schedule_id"] = mysql_sched_id
            conn.execute("INSERT INTO web_plans(id, user_id, draft_revision, state) VALUES (?,?,?,?)",
                         (plan_id, user_id, draft.revision, encode(state)))
            activate_plan(conn, user_id, data.operation_id, request, plan_id)
            existing = plan_id, draft.revision, state
    return present(user_id, *existing, lang)


@router.get("/{plan_id}")
def detail(plan_id: UUID, lang: Language = "vi", current: Session = Depends(planner)):
    with database() as conn:
        row, state = stored_plan(conn, current.user.id, str(plan_id))
    return present(current.user.id, str(plan_id), row["draft_revision"], state, lang)


@router.get("/{plan_id}/snapshot")
def snapshot(plan_id: UUID, current: Session = Depends(planner)):
    with database() as conn:
        _, state = stored_plan(conn, current.user.id, str(plan_id))
    return export_file(encode(state["input_snapshot"]), "input_snapshot.json", "application/json")


@router.post("/{plan_id}/conflicts")
def analyze(plan_id: UUID, data: ConflictRequest, lang: Language = "vi", current: Session = Depends(planner)):
    user_id, plan_id = current.user.id, str(plan_id)
    with database() as conn:
        row, state = stored_plan(conn, user_id, plan_id)
        require_current(conn, user_id, row)
    verify_version(state, data.expected_version)
    engine = load_planning_session(state)
    asyncio.run(engine.analyze(data.task_id, get_settings()))
    report, scoped = engine.reports[data.task_id]
    # Keep analyses for other targets that completed while solving this target.
    with database(write=True) as conn:
        current_row, current_state = stored_plan(conn, user_id, plan_id, for_update=True)
        require_current(conn, user_id, current_row, for_update=True)
        verify_version(current_state, data.expected_version)
        latest = load_planning_session(current_state)
        latest.reports[data.task_id] = (report, scoped)
        state = dump_state(latest, latest.cached_plan, base_of(current_state))
        conn.execute("UPDATE web_plans SET state=? WHERE id=?", (encode(state), plan_id))
    mysql_sync.sync_conflict_analyzed(user_id, state, data.task_id, report)

    return present(user_id, plan_id, row["draft_revision"], state, lang)


@router.post("/{plan_id}/apply")
def apply(plan_id: UUID, data: ApplyRequest, lang: Language = "vi", current: Session = Depends(planner)):
    user_id, plan_id = current.user.id, str(plan_id)
    request = {**data.model_dump(mode="json"), "plan_id": plan_id}
    with database() as conn:
        row, state = stored_plan(conn, user_id, plan_id)
        prior = cached_operation(conn, user_id, data.operation_id, "apply", request)
        if prior:
            return present(user_id, plan_id, row["draft_revision"], prior, lang)
        require_current(conn, user_id, row)
    verify_version(state, data.expected_version)
    engine = load_planning_session(state)
    if data.task_id not in engine.reports:
        raise WebError(409, "ANALYSIS_REQUIRED", "Hãy phân tích phương án trước khi áp dụng.")
    report, _ = engine.reports[data.task_id]
    option = next((value for value in report.options if value.option_id == data.option_id), None)
    if option is None or not option.is_available or (data.option_id != 2 and data.duration is not None):
        raise WebError(422, "OPTION_INVALID", "Phương án không khả dụng.")
    task = next(task for task in engine.context.tasks if task.id == data.task_id)
    result = engine.apply(data.task_id, data.option_id, data.expected_version, data.duration)
    action = dict(option.action_payload)
    if data.option_id == 2 and data.duration is not None:
        action["new_duration"] = data.duration
    applied = {
        "source": "conflict_option", "target_task_id": task.id, "target_task_name": task.name,
        "option_id": data.option_id, "duration_min": action.get("new_duration"), "action_payload": action,
        "schedule_version": engine.context.schedule_version,
    }
    updated = dump_state(engine, result, {**base_of(state), "manual_adjusted": False, "applied": [*state["applied"], applied]})
    new_mysql_id = mysql_sync.sync_option_applied(
        user_id, state.get("mysql_schedule_id"), updated, data.task_id, data.option_id, action.get("new_duration")
    )
    if new_mysql_id is not None:
        updated["mysql_schedule_id"] = new_mysql_id
    with database(write=True) as conn:
        prior = cached_operation(conn, user_id, data.operation_id, "apply", request)
        if prior:
            updated = prior
        else:
            current_row, current_state = stored_plan(conn, user_id, plan_id, for_update=True)
            require_current(conn, user_id, current_row, for_update=True)
            verify_version(current_state, data.expected_version)
            conn.execute("UPDATE web_plans SET state=? WHERE id=?", (encode(updated), plan_id))
            save_operation(conn, user_id, data.operation_id, "apply", request, updated)
    return present(user_id, plan_id, row["draft_revision"], updated, lang)


@router.post("/{plan_id}/move")
def move(plan_id: UUID, data: MoveRequest, lang: Language = "vi", current: Session = Depends(planner)):
    return adjust_plan(plan_id, data, lang, current, "move", move_block)


@router.post("/{plan_id}/reserve")
def reserve(plan_id: UUID, data: ReserveRequest, lang: Language = "vi", current: Session = Depends(planner)):
    if data.kind != "prep" and data.minutes > 60:
        raise WebError(422, "INVALID_INPUT", "Thời lượng tối đa là 60 phút.")
    return adjust_plan(plan_id, data, lang, current, "reserve", resize_reserve)


def adjust_plan(plan_id, data, lang, current, operation, update):
    user_id, plan_id = current.user.id, str(plan_id)
    request = {**data.model_dump(mode="json"), "plan_id": plan_id}
    with database(write=True) as conn:
        row, state = stored_plan(conn, user_id, plan_id, for_update=True)
        prior = cached_operation(conn, user_id, data.operation_id, operation, request)
        if prior is None:
            require_current(conn, user_id, row, for_update=True)
            verify_version(state, data.expected_version)
            session = load_planning_session(state)
            fields = data.model_dump(exclude={"expected_version", "operation_id"})
            context, result = update(session.context, session.cached_plan, **fields)
            if context is not session.context:
                session.context = context
                session.cached_plan = result
                session.hint_chunks = result.chunks
                session.reports.clear()
                state = dump_state(session, result, {**base_of(state), "manual_adjusted": True})
                mysql_sync.mirror_manual_move(conn, user_id, state)
                conn.execute("UPDATE web_plans SET state=? WHERE id=?", (encode(state), plan_id))
            save_operation(conn, user_id, data.operation_id, operation, request, state)
        else:
            state = prior
    return present(user_id, plan_id, row["draft_revision"], state, lang)


def history_record(state):
    return build_history_record(
        context=state["context"], result=state["result"], week_start=state["week_start"],
        selection={"source": "conflict_options" if state["applied"] else "initial_schedule",
                   "applied_options": state["applied"],
                   **({"manual_adjusted": True} if state.get("manual_adjusted") else {})},
        input_snapshot=state["input_snapshot"],
    )


def insert_history(conn, user_id, record):
    rows = conn.execute("SELECT record FROM web_history WHERE user_id=? AND week_start=?",
                        (user_id, record["week_start"]))
    number_history_record(record, [json.loads(row["record"]) for row in rows])
    conn.execute("INSERT INTO web_history(user_id, id, week_start, record) VALUES (?,?,?,?)",
                 (user_id, record["id"], record["week_start"], encode(record)))
    return record


@router.post("/{plan_id}/history", status_code=201)
def save_history(plan_id: UUID, data: VersionedOperation, current: Session = Depends(planner)):
    user_id, plan_id = current.user.id, str(plan_id)
    request = {**data.model_dump(mode="json"), "plan_id": plan_id}
    with database(write=True) as conn:
        # SQLite serializes writes at BEGIN IMMEDIATE. Lock this account's row
        # on MySQL before reading the prompt state or numbering history.
        if getattr(conn, "is_mysql", False):
            conn.execute("SELECT id FROM users WHERE id=? FOR UPDATE", (user_id,)).fetchone()
        prior = cached_operation(conn, user_id, data.operation_id, "history", request)
        if prior:
            return prior
        row, state = stored_plan(conn, user_id, plan_id)
        require_current(conn, user_id, row)
        verify_version(state, data.expected_version)
        record = insert_history(conn, user_id, history_record(state))
        key = register_rating_schedule(conn, user_id, state["context"], state["result"], state["week_start"], state["applied"])
        response = {**record, "schedule_key": key, "rating_prompt": claim_rating_prompt(conn, user_id)}
        save_operation(conn, user_id, data.operation_id, "history", request, response)
    mysql_sync.sync_history_saved(user_id, state, record)

    return response


class Finalize(BaseModel):
    expected_version: int = Field(ge=0)


def finalize_state(conn, user_id, plan_id, expected_version):
    row, state = stored_plan(conn, user_id, plan_id)
    require_current(conn, user_id, row)
    verify_version(state, expected_version)
    key = register_rating_schedule(conn, user_id, state["context"], state["result"], state["week_start"], state["applied"])
    return key, state


@router.post("/{plan_id}/finalize")
def finalize(plan_id: UUID, data: Finalize, current: Session = Depends(planner)):
    with database(write=True) as conn:
        key, _ = finalize_state(conn, current.user.id, str(plan_id), data.expected_version)
    return {"schedule_key": key}


@router.post("/{plan_id}/download")
def download(plan_id: UUID, data: Finalize, current: Session = Depends(planner)):
    with database(write=True) as conn:
        key, state = finalize_state(conn, current.user.id, str(plan_id), data.expected_version)
    record = history_record(state)
    return export_file(encode({**record, "schedule_key": key}), f"schedule_{state['week_start']}.json", "application/json")
