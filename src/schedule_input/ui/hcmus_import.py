"""Review OCR drafts within the fixed-task editor before saving them."""

from copy import deepcopy
from datetime import datetime
from hashlib import sha256

import streamlit as st

from ..application.hcmus_ocr import (
    HcmusOcrError,
    extract_hcmus_drafts,
    load_timetable_image,
    recognize_blocks,
)
from ..application.services import TaskInputService
from ..infrastructure.repositories import InMemoryRepository

_FIELDS = ("name", "repeat", "one_off_date", "start", "end",
           "prep_min", "after_min", "removable_when_busy")


def _validate_drafts(service, rows):
    temporary = TaskInputService(deepcopy(service.data), InMemoryRepository(), service.now_override)
    errors = []
    selected = 0
    for number, row in enumerate(rows, 1):
        if not row.get("include"):
            continue
        selected += 1
        fields = {field: row.get(field) for field in _FIELDS}
        if isinstance(fields["one_off_date"], datetime):
            fields["one_off_date"] = fields["one_off_date"].date()
        if fields["repeat"] and fields["one_off_date"]:
            errors.append((number, "Chọn thứ lặp hoặc ngày diễn ra, không chọn cả hai."))
            continue
        report = temporary.submit_fixed_task(fields)
        if report.has_errors():
            errors.extend((number, issue.message) for issue in report.issues if issue.severity.value == "Error")
    return temporary.data, selected, errors


def render_hcmus_import(service, lang):
    """Return True after a successful import so the caller can refresh its task list."""
    def label(vi, en):
        return vi if lang == "vi" else en

    draft_key = "hcmus_ocr_draft"
    notice = st.session_state.pop("hcmus_ocr_notice", None)
    if notice is not None:
        st.success(label(f"Đã thêm {notice} việc cố định.", f"Added {notice} fixed tasks."))

    is_open = st.session_state.get("hcmus_ocr_open", False)
    button_label = (label("Đóng phần nhập ảnh", "Close image import") if is_open
                    else label("Nhập lịch học từ ảnh", "Import timetable from image"))
    if st.button(button_label, key="hcmus_ocr_open_button"):
        is_open = not is_open
        st.session_state.hcmus_ocr_open = is_open
    if not is_open:
        return False
    upload = st.file_uploader(label("Ảnh chụp bảng lịch học", "Timetable screenshot"),
                              type=["png", "jpg", "jpeg"], key="hcmus_ocr_upload")
    if upload is None:
        st.session_state.pop(draft_key, None)
        return False

    content = upload.getvalue()
    digest = sha256(content).hexdigest()
    draft = st.session_state.get(draft_key)
    if draft and draft["digest"] != digest:
        st.session_state.pop(draft_key)
        draft = None
    try:
        image = load_timetable_image(content)
    except HcmusOcrError as exc:
        st.error(str(exc))
        return False

    st.image(image, caption=label("Ảnh nguồn", "Source image"), use_container_width=True)
    if st.button(label("Đọc lịch học", "Read timetable"), key="hcmus_ocr_read"):
        with st.spinner(label("Đang đọc ảnh...", "Reading image...")):
            try:
                rows, issues = extract_hcmus_drafts(image, recognize_blocks(image))
            except HcmusOcrError as exc:
                st.error(str(exc))
                return False
        revision = st.session_state.get("hcmus_ocr_revision", 0) + 1
        st.session_state.hcmus_ocr_revision = revision
        draft = {"digest": digest, "rows": rows, "issues": issues, "revision": revision}
        st.session_state[draft_key] = draft

    if draft is None:
        return False

    for issue in draft["issues"]:
        st.warning(issue)
    week = service.data.window.week_start
    st.caption(label(f"Tuần đang lập lịch bắt đầu ngày {week:%d/%m/%Y}.",
                     f"Planning week starts on {week:%d/%m/%Y}."))
    st.caption(label(
        "Kiểm tra từng dòng với ảnh nguồn. Sửa thông tin, bỏ chọn hoặc xóa dòng không cần nhập. "
        "Dùng T2–T7, CN cho lịch lặp. Với lịch một lần, xóa thứ lặp và chọn ngày.",
        "Check each row against the image. Edit, deselect, or delete rows. "
        "For a one-time event, clear the weekday and pick a date.",
    ))
    edited = st.data_editor(
        draft["rows"],
        key=f"hcmus_ocr_editor_{draft['revision']}",
        num_rows="dynamic",
        hide_index=True,
        use_container_width=True,
        disabled=["source"],
        column_config={
            "include": st.column_config.CheckboxColumn(label("Nhập", "Import"), default=True),
            "name": st.column_config.TextColumn(label("Tên việc", "Task name")),
            "repeat": st.column_config.TextColumn(label("Thứ lặp", "Weekday")),
            "one_off_date": st.column_config.DateColumn(label("Ngày diễn ra", "Date"), format="DD/MM/YYYY"),
            "start": st.column_config.TextColumn(label("Bắt đầu", "Start"), help="HH:mm"),
            "end": st.column_config.TextColumn(label("Kết thúc", "End"), help="HH:mm"),
            "prep_min": st.column_config.NumberColumn(label("Chuẩn bị (phút)", "Prep (min)"), min_value=0, max_value=90, step=1, default=0),
            "after_min": st.column_config.NumberColumn(label("Dự trù sau (phút)", "After (min)"), min_value=0, max_value=60, step=1, default=0),
            "removable_when_busy": st.column_config.CheckboxColumn(label("Có thể xóa khi bận", "Can be removed"), default=False),
            "source": st.column_config.TextColumn(label("Chữ đọc từ ô lịch", "OCR source text")),
        },
    )
    if not st.button(label("Xác nhận nhập vào việc cố định", "Add selected fixed tasks"),
                     key="hcmus_ocr_confirm", type="primary"):
        return False

    candidate, selected, errors = _validate_drafts(service, edited)
    if errors:
        for number, message in errors:
            st.error(f"{label('Dòng', 'Row')} {number}: {message}")
        return False
    if not selected:
        st.info(label("Hãy chọn ít nhất một dòng để nhập.", "Select at least one row to import."))
        return False
    try:
        service.repository.save(candidate, service.now_override)
    except (OSError, ValueError) as exc:
        st.error(label("Chưa lưu được các việc đã chọn: ", "Could not save the selected tasks: ") + str(exc))
        return False
    service.history.append(service.data)
    service.data = candidate
    st.session_state.pop(draft_key)
    st.session_state.hcmus_ocr_notice = selected
    return True
