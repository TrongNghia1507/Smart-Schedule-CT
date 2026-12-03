"""Move calendar blocks without re-solving or changing their durations."""
from __future__ import annotations

from .models import ConflictContext, Interval, PlanResult, WEEK
from .scheduler import contiguous_free_slots

DAY = WEEK // 7


def _fits(start: int, end: int, slots: list[tuple[int, int]]) -> bool:
    return any(left <= start and end <= right for left, right in slots)


def _overlaps(start: int, end: int, occupied: list[tuple[int, int]]) -> bool:
    return any(start < right and left < end for left, right in occupied)


def move_block(context: ConflictContext, result: PlanResult, *, kind: str, ref_id: str,
               old_start: int, new_start: int) -> tuple[ConflictContext, PlanResult]:
    """Validate a single work session or a fixed occurrence with its reserved time."""
    delta = new_start - old_start
    chunks = result.chunks
    fixed = context.fixed_tasks
    if kind == "deadline":
        chunk = next((c for c in chunks if c.task_id == ref_id and c.start == old_start), None)
        if chunk is None:
            raise ValueError("Không tìm thấy khối công việc cần dời.")
        if not delta:
            return context, result
        task = next(t for t in context.tasks if t.id == chunk.task_id)
        end, buffer_end = chunk.end + delta, chunk.buffer_end + delta
        if new_start < max(context.now_minute, task.earliest_start):
            raise ValueError("Giờ mới sớm hơn thời điểm được phép bắt đầu.")
        if buffer_end > task.deadline:
            raise ValueError("Công việc và thời gian nghỉ phải kết thúc trước hoặc đúng hạn.")
        if new_start // DAY != (end - 1) // DAY:
            raise ValueError("Một lần làm việc phải nằm trong cùng một ngày.")
        if not _fits(new_start, buffer_end, contiguous_free_slots(context)):
            raise ValueError("Khung giờ này trùng với giờ ngủ hoặc việc cố định.")
        if _overlaps(new_start, buffer_end, [(c.start, c.buffer_end) for c in chunks if c is not chunk]):
            raise ValueError("Khung giờ này trùng với công việc khác hoặc thời gian nghỉ.")
        moved = chunk.model_copy(update={"start": new_start, "end": end, "buffer_end": buffer_end})
        chunks = sorted((moved if c is chunk else c for c in chunks), key=lambda c: (c.start, c.end, c.task_id))
    else:
        selected = next((item for item in fixed if item.id == ref_id and
                         item.interval.start == old_start and not item.ancillary), None)
        if selected is None:
            raise ValueError("Không tìm thấy khối công việc cần dời.")
        if not delta:
            return context, result
        group_id = selected.group or selected.id
        group = [item for item in fixed if (item.group or item.id) == group_id]
        remaining = [item for item in fixed if (item.group or item.id) != group_id]
        available = contiguous_free_slots(context.model_copy(update={"fixed_tasks": remaining}))
        occupied = [(chunk.start, chunk.buffer_end) for chunk in chunks]
        moved = []
        for item in group:
            start, end = item.interval.start + delta, item.interval.end + delta
            if start < context.now_minute:
                raise ValueError("Giờ mới sớm hơn thời điểm được phép bắt đầu.")
            if end > WEEK:
                raise ValueError("Khối công việc phải nằm trong tuần đang lập lịch.")
            if not _fits(start, end, available):
                raise ValueError("Khung giờ này trùng với giờ ngủ hoặc việc cố định.")
            if _overlaps(start, end, occupied):
                raise ValueError("Khung giờ này trùng với công việc khác hoặc thời gian nghỉ.")
            moved.append(item.model_copy(update={"interval": Interval(start=start, end=end)}))
        fixed = remaining + moved

    updated = context.model_copy(update={"fixed_tasks": fixed, "schedule_version": context.schedule_version + 1})
    return updated, result.model_copy(update={"chunks": chunks, "solver_status": "FEASIBLE"})


def resize_reserve(context: ConflictContext, result: PlanResult, *, kind: str, ref_id: str,
                   old_start: int, minutes: int) -> tuple[ConflictContext, PlanResult]:
    """Keep a reserve attached to its work session or fixed occurrence."""
    fixed, chunks = context.fixed_tasks, result.chunks
    edited_chunk = None
    piece = None
    if kind == "break":
        if minutes % 5:
            raise ValueError("Thời gian nghỉ phải chia hết cho 5 phút.")
        edited_chunk = next((c for c in chunks if c.task_id == ref_id and c.start == old_start), None)
        if edited_chunk is None:
            raise ValueError("Không tìm thấy phiên làm việc.")
        start, end = edited_chunk.end, edited_chunk.end + minutes
        task = next(t for t in context.tasks if t.id == ref_id)
        if end > task.deadline:
            raise ValueError("Công việc và thời gian nghỉ phải kết thúc trước hoặc đúng hạn.")
        if end == edited_chunk.buffer_end:
            return context, result
    else:
        suffix = ".prep" if kind == "prep" else ".back"
        piece = next((item for item in fixed if item.id == ref_id and item.interval.start == old_start
                      and item.ancillary and item.id.endswith(suffix)), None)
        if piece is None:
            raise ValueError("Không tìm thấy khối thời gian đi kèm.")
        group_id = piece.group or piece.id.rsplit(".", 1)[0]
        group = [item.interval for item in fixed if not item.ancillary
                 and (item.group or item.id.rsplit(".", 1)[0]) == group_id]
        if not group:
            raise ValueError("Không tìm thấy công việc đi kèm.")
        if minutes == piece.interval.end - piece.interval.start:
            return context, result
        if kind == "prep":
            end = min(interval.start for interval in group)
            start = end - minutes
        else:
            start = max(interval.end for interval in group)
            end = start + minutes

    remaining = [item for item in fixed if item is not piece]
    if minutes:
        available = contiguous_free_slots(context.model_copy(update={"fixed_tasks": remaining}))
        if not _fits(start, end, available):
            raise ValueError("Khung giờ này trùng với giờ ngủ hoặc việc cố định.")
        occupied = [(c.start, c.buffer_end) for c in chunks if c is not edited_chunk]
        if _overlaps(start, end, occupied):
            raise ValueError("Khung giờ này trùng với công việc khác hoặc thời gian nghỉ.")

    if edited_chunk is not None:
        chunks = [c.model_copy(update={"buffer_end": end}) if c is edited_chunk else c for c in chunks]
    if piece is not None and minutes:
        remaining.append(piece.model_copy(update={"interval": Interval(start=start, end=end)}))
    updated = context.model_copy(update={"fixed_tasks": remaining, "schedule_version": context.schedule_version + 1})
    return updated, result.model_copy(update={"chunks": chunks, "solver_status": "FEASIBLE"})
