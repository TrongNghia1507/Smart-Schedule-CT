import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.web.app import app
from backend.web.migrate import migrate
from backend.web.storage import db_path
from conflict_resolver.planning import PlanningSession
from user_portal import auth, rating_schema
from user_portal.db import connect

API = "/api/v1"
PASSWORD = "test-password"


@pytest.fixture(autouse=True)
def portal(tmp_path, monkeypatch):
    monkeypatch.delenv("SCHEDULE_PORTAL_DB", raising=False)
    monkeypatch.setenv("SCHEDULE_WEB_DATA_DIR", str(tmp_path / "web"))
    monkeypatch.setenv("SCHEDULE_ADMIN_PASSWORD", PASSWORD)
    monkeypatch.setenv("SCHEDULE_SECURE_COOKIE", "false")
    monkeypatch.setenv("AI_ENABLED", "false")


def register(client, username):
    response = client.post(API + "/auth/register", json={
        "username": username, "full_name": "Người kiểm thử", "email": "",
        "user_group": auth.USER_GROUPS[0], "password": PASSWORD, "confirm": PASSWORD, "consent": True,
    })
    assert response.status_code == 201, response.text
    return {"X-CSRF-Token": response.json()["csrf"]}


def change(client, headers, revision, **command):
    return client.post(API + "/draft/changes", json={"expected_revision": revision, **command}, headers=headers)


def test_hcmus_image_preview_and_selected_import(monkeypatch):
    image_module = pytest.importorskip("PIL.Image")
    draw_module = pytest.importorskip("PIL.ImageDraw")
    from schedule_input.application import hcmus_ocr

    image = image_module.new("RGB", (450, 175), "white")
    draw = draw_module.Draw(image)
    left, right = 20, 430
    top, bottom = 18, 154
    for x in (left, 170, 300, right):
        draw.line((x, top, x, bottom), fill="#b5b5b5")
    for y in (top, 56, 105, bottom):
        draw.line((left, y, right, y), fill="#b5b5b5")
    content = BytesIO()
    image.save(content, format="PNG")
    block = hcmus_ocr.TextBlock
    monkeypatch.setattr(hcmus_ocr, "recognize_blocks", lambda _: [
        block("Tên MH", (30, 23, 100, 44)),
        block("Lịch LT", (180, 23, 250, 44)),
        block("Lịch TH", (310, 23, 380, 44)),
        block("Mạng máy tính", (30, 66, 150, 82)),
        block("T2 08:00-10:00 (E.123)", (175, 66, 291, 82)),
        block("T4 14:00-15:00", (310, 66, 415, 82)),
        block("Ngoại khóa", (30, 115, 140, 131)),
    ])
    monkeypatch.setattr(hcmus_ocr, "_recognize_vietnamese_names", lambda *_: ["", ""])

    path = API + "/draft/image-imports"
    with TestClient(app) as client:
        headers = register(client, "hcmus_image_import")
        assert client.post(path + "/preview", content=content.getvalue()).status_code == 403
        bad_image = client.post(path + "/preview", headers=headers, content=b"invalid")
        assert (bad_image.status_code, bad_image.json()["code"]) == (422, "IMAGE_IMPORT_INVALID")

        response = client.post(path + "/preview", headers=headers, content=content.getvalue())
        assert response.status_code == 200, response.text
        preview = response.json()
        assert [(row["name"], row["repeat"], row["start"], row["end"], row["include"])
                for row in preview["rows"]] == [
            ("Mạng máy tính (LT)", "mon", "08:00", "10:00", True),
            ("Mạng máy tính (TH)", "wed", "14:00", "15:00", True),
            ("Ngoại khóa", "", "", "", False),
        ]
        assert preview["warnings"]
        assert client.get(API + "/draft").json()["fixed_tasks"] == []

        selected = {k: v for k, v in preview["rows"][1].items() if k not in ("row", "source", "include")}
        selected.update(name="Mạng máy tính thực hành", prep_min=15, removable_when_busy=True)
        invalid = {**selected, "name": "Giờ sai", "end": "19:99"}
        command = {"expected_revision": preview["revision"], "rows": [selected]}
        assert client.post(path, headers=headers, json={**command, "rows": [selected, invalid]}).status_code == 422
        assert client.get(API + "/draft").json()["fixed_tasks"] == []
        saved = client.post(path, headers=headers, json=command)
        assert saved.status_code == 200, saved.text
        tasks = saved.json()["fixed_tasks"]
        assert len(tasks) == 1
        assert tasks[0]["name"] == "Mạng máy tính thực hành"
        assert int(tasks[0]["prep_min"]) == 15
        assert tasks[0]["removable_when_busy"] == "Có"
        assert client.post(path, headers=headers, json=command).status_code == 409
        assert change(client, headers, saved.json()["revision"], action="undo").json()["fixed_tasks"] == []


def test_draft_revision_csv_undo_and_auth():
    with TestClient(app) as client:
        assert client.get(API + "/ready").json() == {"status": "ready"}
        assert client.get(API + "/draft").status_code == 401
        headers = register(client, "tester")
        draft = client.get(API + "/draft").json()
        assert change(client, {}, 0, action="sample").status_code == 403
        assert client.get(API + "/admin/overview").status_code == 403
        cookie = dict(client.cookies)
        with TestClient(app, cookies=cookie) as second_tab, ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(change, client, headers, 0, action="settings",
                                week_start=draft["settings"]["week_start"], sleep_start="23:30", sleep_end="05:00")
            second = pool.submit(change, second_tab, headers, 0, action="sample")
            assert sorted((first.result().status_code, second.result().status_code)) == [200, 409]
        assert change(client, headers, 1, action="undo").json()["fixed_tasks"] == []

        csv = ("task_type,name,repeat,one_off_date,start,end\n"
               "fixed,Đọc sách,mon,,08:00,09:00\nfixed,Giờ sai,tue,,12:99,13:00\n").encode("utf-8-sig")
        preview = client.post(API + "/draft/imports/preview", headers=headers, content=csv).json()
        assert preview["valid"] == 1
        assert preview["rows"][1]["line"] == 3
        result = client.post(API + "/draft/imports", params={"expected_revision": preview["revision"]},
                             headers=headers, content=csv)
        assert result.status_code == 200, result.text
        draft = result.json()
        assert len(draft["fixed_tasks"]) == 1
        assert client.get(API + "/draft/export").content.startswith(b"\xef\xbb\xbf")
        event = next(event for event in client.get(API + "/draft/preview").json()["events"] if event.get("editable"))
        moved = change(client, headers, draft["revision"], action="move", task_id=draft["fixed_tasks"][0]["id"],
                       old_start=event["start"], new_start=event["start"].replace("08:00", "08:20"))
        assert moved.json()["fixed_tasks"][0]["start"] == "08:20", moved.text
        undo_move = change(client, headers, moved.json()["revision"], action="undo").json()
        assert undo_move["fixed_tasks"][0]["start"] == "08:00"
        assert undo_move["can_undo"]
        assert change(client, headers, undo_move["revision"], action="undo").json()["fixed_tasks"] == []
        assert client.post(API + "/auth/logout", headers=headers).status_code == 204
        with TestClient(app, cookies=cookie) as stale:
            assert stale.get(API + "/auth/me").status_code == 401


@pytest.mark.parametrize(("today", "monday"), [
    (datetime(2026, 12, 4, 12), date(2026, 12, 7)),
    (datetime(2027, 1, 17, 12), date(2027, 1, 18)),
])
def test_load_sample_uses_updated_tasks_for_next_week(monkeypatch, today, monday):
    monkeypatch.setattr("backend.web.draft.now_vn_naive", lambda: today)
    with TestClient(app) as client:
        headers = register(client, "sample_tasks")
        loaded = change(client, headers, 0, action="sample")
        assert loaded.status_code == 200, loaded.text
        draft = loaded.json()
        assert draft["settings"]["week_start"] == monday.isoformat()
        assert len(draft["fixed_tasks"]) == 15
        assert len(draft["deadline_tasks"]) == 8
        running = next(task for task in draft["fixed_tasks"] if task["name"] == "Chạy bộ")
        assert running["repeat"] == "wed,thu,fri,sat"
        assert running["removable_when_busy"] == "Có"
        lab = next(task for task in draft["fixed_tasks"] if task["name"] == "LAB CT")
        assert lab["after_min"] == "30"
        study = next(task for task in draft["deadline_tasks"] if task["name"] == "Tự học THI VTP2")
        assert study["earliest_start"] == ""
        assert study["deadline"] == f"{monday + timedelta(days=2)}T23:00"
        assert (study["importance"], study["remaining_min"], study["chunk_max"]) == ("2", "420", "240")
        system = next(task for task in draft["deadline_tasks"] if task["name"] == "SP Hệ thống dd")
        assert (system["remaining_min"], system["deadline"]) == ("240", f"{monday + timedelta(days=6)}T23:59")
        assert not any(issue["severity"] == "error" for issue in draft["issues"])
        assert client.get(API + "/draft").json()["deadline_tasks"] == draft["deadline_tasks"]
        assert change(client, headers, draft["revision"], action="undo").json()["fixed_tasks"] == []


def test_conflict_and_rating_survive_restart():
    with TestClient(app) as client:
        headers = register(client, "conflict")
        draft = client.get(API + "/draft").json()
        week = date.fromisoformat(draft["settings"]["week_start"]) + timedelta(days=7)
        assert change(client, headers, 0, action="settings", week_start=week.isoformat(),
                      sleep_start="23:00", sleep_end="05:00").status_code == 200
        task = change(client, headers, 1, action="task", fixed=False, fields={
            "name": "Việc sát giờ", "deadline": f"{week}T05:15", "remaining_min": 60,
            "chunk_min": 60, "chunk_max": 60, "buffer_min": 0, "mandatory": "Có",
        })
        assert task.status_code == 200, task.text
        request = {"expected_revision": 2, "operation_id": str(uuid4())}
        planned = client.post(API + "/plans", headers=headers, json=request)
        assert planned.status_code == 201, planned.text
        plan = planned.json()
        assert client.post(API + "/plans", headers=headers, json=request).json()["id"] == plan["id"]
        assert plan["status"] == "NOT_FOUND"
        path = f"{API}/plans/{plan['id']}"
        target = plan["unscheduled"][0]["id"]
        analysis_request = {"task_id": target, "expected_version": 0}
        analysis = client.post(path + "/conflicts", headers=headers, json=analysis_request)
        assert analysis.status_code == 200, analysis.text
        assert len(analysis.json()["reports"][target]["options"]) == 3
        cookie = dict(client.cookies)

    with TestClient(app, cookies=cookie) as client:
        assert target in client.get(API + "/plans/latest").json()["reports"]
        apply_request = {**analysis_request, "option_id": 1, "operation_id": str(uuid4())}
        applied = client.post(path + "/apply", headers=headers, json=apply_request)
        assert applied.status_code == 200, applied.text
        assert applied.json()["version"] == 1
        assert not applied.json()["unscheduled"]
        assert client.post(path + "/apply", headers=headers, json=apply_request).json()["version"] == 1
        assert client.post(path + "/apply", headers=headers,
                           json={**apply_request, "operation_id": str(uuid4())}).status_code == 409
        assert client.get(API + "/history").json() == []
        save_request = {"expected_version": 1, "operation_id": str(uuid4())}
        saved = client.post(path + "/history", headers=headers, json=save_request)
        assert saved.status_code == 201, saved.text
        assert saved.json()["rating_prompt"] is False
        key = saved.json()["schedule_key"]
        pending_rating = client.get(f"{API}/ratings/{key}")
        assert pending_rating.status_code == 200, pending_rating.text
        assert pending_rating.json()["rating"] is None
        assert client.post(path + "/history", headers=headers, json=save_request).json() == saved.json()
        history = client.get(API + "/history").json()
        assert len(history) == 1
        detail = client.get(f"{API}/history/{history[0]['id']}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["entries"] == []
        payload = {"expected_version": 1}
        assert client.post(path + "/finalize", headers=headers, json=payload).json()["schedule_key"] == key
        final_download = client.post(path + "/download", headers=headers, json=payload)
        assert final_download.json()["schedule_key"] == key
        with connect(db_path()) as conn:
            assert conn.execute("SELECT COUNT(*) FROM finalized_schedules").fetchone()[0] == 1

        ratings_path = f"{API}/ratings/{key}"
        rating = {
            "criteria": {item["key"]: {"importance": 4, "satisfaction": None} for item in rating_schema.CRITERIA},
            "tradeoffs": {item["key"]: 0 for item in rating_schema.TRADEOFFS}, "overall": 4,
            "adoption": rating_schema.ADOPTION_OPTIONS[0], "vs_manual": None,
            "conflict_clarity": 4, "problems": [], "comment_good": "Dễ dùng",
        }
        assert client.put(ratings_path, headers=headers, json=rating).status_code == 200
        updated = client.put(ratings_path, headers=headers, json={**rating, "overall": 5, "nps": 8})
        assert updated.status_code == 200, updated.text
        assert updated.json()["rating"]["overall"] == 5
        assert "nps" not in updated.json()["rating"]
        with TestClient(app) as someone_else:
            other_headers = register(someone_else, "different")
            assert someone_else.get(path).status_code == 404
            assert someone_else.get(ratings_path).status_code == 404
            assert someone_else.post(f"{API}/history/{saved.json()['id']}/rating", headers=other_headers).status_code == 404
            assert someone_else.get(API + "/history").json() == []

    with TestClient(app) as admin:
        response = admin.post(API + "/auth/login", json={"username": "admin", "password": PASSWORD})
        assert response.status_code == 200
        overview = admin.get(API + "/admin/overview").json()
        assert overview["kpi"]["ratings_total"] == 1
        trends = overview["user_trends"]
        assert len(trends["questions"]) == 5
        assert all(question["n"] == question["balanced"] == 1 for question in trends["questions"])
        assert trends["priorities"] == []
        assert "password_hash" not in overview["users"][0]
        rating_csv = admin.get(API + "/admin/ratings.csv", params={"score": 5}).content
        assert rating_csv.startswith(b"\xef\xbb\xbf")
        assert "Giới thiệu (0-10)" not in rating_csv.decode("utf-8-sig").splitlines()[0]
        assert b"conflict" not in admin.get(API + "/admin/ratings.csv", params={"score": 4}).content
        assert b"conflict" in admin.get(API + "/admin/ratings.csv",
                                       params=[("score", 4), ("score", 5), ("group", "other"),
                                               ("group", auth.USER_GROUPS[0])]).content
        assert admin.get(API + "/admin/ratings.csv", params={"empty": True}).content == b"\xef\xbb\xbf"


@pytest.mark.parametrize(("option_id", "expected_minutes"), [(1, 0), (2, 260), (3, 420)])
def test_rerun_keeps_verified_conflict_plan(option_id, expected_minutes, monkeypatch):
    with TestClient(app) as client:
        headers = register(client, "rerun_verified")
        week = date(2026, 11, 23)
        sunday = week + timedelta(days=6)
        draft = change(client, headers, 0, action="settings", week_start=week.isoformat(),
                       sleep_start="22:00", sleep_end="07:30").json()
        draft = change(client, headers, draft["revision"], action="task", fixed=True, fields={
            "name": "Việc cố định thử nghiệm", "one_off_date": sunday.isoformat(),
            "start": "12:05", "end": "22:00", "removable_when_busy": "Có",
        }).json()
        draft = change(client, headers, draft["revision"], action="task", fixed=False, fields={
            "name": "SP Hệ thống dd", "deadline": f"{sunday}T23:59", "earliest_start": f"{sunday}T07:30",
            "remaining_min": 420, "chunk_min": 45, "chunk_max": 90, "buffer_min": 5,
            "mandatory": "Không", "importance": 1,
        }).json()
        task = draft["deadline_tasks"][0]
        for index in range(7):
            day = week + timedelta(days=index % 6)
            draft = change(client, headers, draft["revision"], action="task", fixed=False, fields={
                "name": f"Việc khác {index + 1}", "deadline": f"{day}T12:00", "earliest_start": f"{day}T08:00",
                "remaining_min": 60, "chunk_min": 60, "chunk_max": 60, "buffer_min": 0,
            }).json()

        def run(tab=client, *, later=60, earlier=0):
            response = tab.post(API + "/plans", headers=headers, json={
                "expected_revision": draft["revision"], "operation_id": str(uuid4()),
                "earlier": earlier, "later": later,
            })
            assert response.status_code == 201, response.text
            return response.json()

        initial = run()
        assert initial["metrics"]["tasks_fully_placed"] == 7
        assert initial["unscheduled"] == [{"id": task["id"], "name": task["name"], "minutes": 420}]
        incomplete = run()  # A run with no explicit choices can still be retried.
        assert incomplete["id"] != initial["id"] and incomplete["unscheduled"] == initial["unscheduled"]
        with connect(db_path()) as conn:
            conn.execute("DELETE FROM web_active_plans")  # Rows created before the active-plan table existed.

        path = f"{API}/plans/{initial['id']}"
        analysis_request = {"task_id": task["id"], "expected_version": initial["version"]}
        analysis = client.post(path + "/conflicts", headers=headers, json=analysis_request)
        assert analysis.status_code == 200, analysis.text
        option = analysis.json()["reports"][task["id"]]["options"][option_id - 1]
        assert option["available"], option
        selection = {**analysis_request, "option_id": option_id, "operation_id": str(uuid4())}
        if option_id == 2:
            assert option["maximum"] == expected_minutes
            selection["duration"] = expected_minutes
        response = client.post(path + "/apply", headers=headers, json=selection)
        assert response.status_code == 200, response.text
        accepted = response.json()
        assert not accepted["unscheduled"]
        assert accepted["metrics"]["tasks_fully_placed"] == accepted["metrics"]["tasks_total"]
        assert accepted["deadline_details"].get(task["id"], {}).get("remaining_min", 0) == expected_minutes
        assert accepted["applied"][0]["option_id"] == option_id
        assert (not any(event["title"] == "Việc cố định thử nghiệm" for event in accepted["events"])) == (option_id == 3)
        assert client.get(API + "/draft").json() == draft
        assert client.get(API + "/plans/latest").json()["id"] == incomplete["id"]

        def forbid_solver(_session):
            pytest.fail("Rerunning a verified schedule must use its stored result")

        with monkeypatch.context() as guard:
            guard.setattr(PlanningSession, "plan", forbid_solver)
            assert run() == accepted
            assert run() == accepted
            assert client.get(API + "/plans/latest").json() == accepted

        different = run(later=0)
        assert different["id"] != accepted["id"] and different["unscheduled"] == initial["unscheduled"]
        assert run(earlier=15)["id"] != accepted["id"]
        assert run() == accepted
        assert client.get(API + "/plans/latest").json() == accepted
        with TestClient(app, cookies=dict(client.cookies)) as reopened:
            assert reopened.get(API + "/plans/latest").json() == accepted

        if option_id == 2:
            draft = change(client, headers, draft["revision"], action="task", fixed=False, task_id=task["id"],
                           fields={**task, "remaining_min": 180}).json()
            assert client.get(API + "/plans/latest").json() is None
            # Both requests start solving before either has a result to reuse.
            both_solving = Barrier(2)
            solve = PlanningSession.plan

            def solve_in_both_tabs(session):
                both_solving.wait(timeout=5)
                return solve(session)

            with monkeypatch.context() as guard, TestClient(app, cookies=dict(client.cookies)) as other:
                guard.setattr(PlanningSession, "plan", solve_in_both_tabs)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    first, second = [pool.submit(run, tab) for tab in (client, other)]
                    changed = first.result()
                    assert second.result() == changed
            assert changed["id"] != accepted["id"] and not changed["applied"]
            assert changed["deadline_details"][task["id"]]["remaining_min"] == 180


def test_rating_prompt_counts_new_plans_per_account():
    def add_task(client, headers):
        draft = client.get(API + "/draft").json()
        week = draft["settings"]["week_start"]
        response = change(client, headers, draft["revision"], action="task", fixed=False, fields={
            "name": "Planning task", "deadline": f"{week}T17:00", "remaining_min": 60,
            "chunk_min": 60, "chunk_max": 60, "buffer_min": 0,
        })
        assert response.status_code == 200, response.text
        return response.json()["revision"]

    def make_plan(client, headers, revision, later=0):
        body = {"expected_revision": revision, "operation_id": str(uuid4()), "later": later}
        response = client.post(API + "/plans", headers=headers, json=body)
        assert response.status_code == 201, response.text
        replay = client.post(API + "/plans", headers=headers, json=body)
        assert replay.json()["id"] == response.json()["id"]
        return response.json()

    def save(client, headers, plan):
        response = client.post(f"{API}/plans/{plan['id']}/history", headers=headers, json={
            "expected_version": plan["version"], "operation_id": str(uuid4()),
        })
        assert response.status_code == 201, response.text
        return response.json()

    with TestClient(app) as client:
        headers = register(client, "rating_cadence")
        revision = add_task(client, headers)
        first = make_plan(client, headers, revision)
        first_saved = save(client, headers, first)
        assert first_saved["rating_prompt"] is False
        assert save(client, headers, first)["rating_prompt"] is False
        assert make_plan(client, headers, revision)["id"] == first["id"]
        manual = client.post(f"{API}/history/{first_saved['id']}/rating", headers=headers)
        assert manual.json()["schedule_key"] == first_saved["schedule_key"]
        make_plan(client, headers, revision, later=1)  # New plans count even without saving them.
        third = make_plan(client, headers, revision, later=2)
        assert save(client, headers, third)["rating_prompt"] is True
        cookies = dict(client.cookies)

    with TestClient(app, cookies=cookies) as client, TestClient(app) as other:
        assert save(client, headers, third)["rating_prompt"] is False
        for later in (3, 4):
            assert save(client, headers, make_plan(client, headers, revision, later))["rating_prompt"] is False
        other_headers = register(other, "other_cadence")
        other_revision = add_task(other, other_headers)
        assert save(other, other_headers, make_plan(other, other_headers, other_revision))["rating_prompt"] is False
        sixth = make_plan(client, headers, revision, later=5)
        with TestClient(app, cookies=cookies) as second_tab, ThreadPoolExecutor(max_workers=2) as pool:
            saves = [pool.submit(save, tab, headers, sixth) for tab in (client, second_tab)]
            assert sorted(future.result()["rating_prompt"] for future in saves) == [False, True]


def test_react_csv_template_and_recurring_calendar_colors():
    with TestClient(app) as client:
        headers = register(client, "calendar")
        draft = client.get(API + "/draft", headers={"Accept-Language": "en"}).json()
        assert draft["issues"][0]["message"] == "Please enter at least one task."
        template = client.get(API + "/draft/example?lang=en")
        assert template.content.startswith(b"\xef\xbb\xbf")
        assert b"Class" in template.content
        imported = client.post(API + "/draft/imports", params={"expected_revision": draft["revision"]},
                               headers=headers, content=template.content).json()
        original = imported["fixed_tasks"][0]
        result = change(client, headers, imported["revision"], action="task", fixed=True, task_id=original["id"],
                        fields=original, color="#182337")
        assert result.status_code == 200, result.text
        preview = client.get(API + "/draft/preview").json()
        events = [event for event in preview["events"] if event.get("editable")]
        assert len(events) == len({event["id"] for event in events}) == 2
        assert {event["textColor"] for event in events} == {"#ffffff"}
        assert all(event["extendedProps"]["task_id"] == original["id"] for event in events)
        snapshot = client.get(API + "/draft/snapshot").json()
        assert "color" not in snapshot["fixed_tasks"][0]
        assert snapshot["fixed_tasks"][0]["after_min"] == 10
        date_in_future = (date.fromisoformat(preview["week_start"]) + timedelta(days=14)).isoformat()
        future = change(client, headers, preview["revision"], action="settings", week_start=date_in_future,
                        sleep_start="23:00", sleep_end="05:00").json()
        live = client.get(API + "/draft/preview?current_week=true").json()
        assert live["week_start"] == preview["week_start"]
        assert client.get(API + "/draft").json()["revision"] == future["revision"]
        live_event = next(event for event in live["events"] if event.get("editable"))
        move = {"action": "move", "task_id": original["id"], "old_start": live_event["start"],
                "new_start": live_event["start"].replace("08:00", "08:10")}
        assert change(client, headers, future["revision"], **move).status_code == 409
        moved = change(client, headers, future["revision"], **move, current_week=True)
        assert moved.status_code == 200, moved.text
        assert moved.json()["fixed_tasks"][0]["start"] == "08:10"
        assert moved.json()["settings"]["week_start"] == date_in_future
        assert moved.json()["colors"][original["id"]] == "#182337"


def test_login_requires_account_to_match_selected_role():
    with TestClient(app) as client:
        register(client, "planner")
        for username, role in (("admin", "user"), ("planner", "admin")):
            denied = client.post(API + "/auth/login", json={
                "username": username, "password": PASSWORD, "role": role,
            })
            assert denied.status_code == 401
            assert client.get(API + "/auth/me").json()["user"]["username"] == "planner"
        planner = client.post(API + "/auth/login", json={
            "username": "planner", "password": PASSWORD, "role": "user",
        })
        assert planner.json()["user"]["role"] == "user"
        assert client.get(API + "/admin/overview").status_code == 403
        admin = client.post(API + "/auth/login", json={
            "username": "admin", "password": PASSWORD, "role": "admin",
        })
        assert admin.json()["user"]["role"] == "admin"
        assert client.get(API + "/admin/overview").status_code == 200
        assert client.get(API + "/draft").status_code == 403


def test_legacy_draft_and_color_import(tmp_path):
    source_dir = tmp_path / "old"
    source = source_dir / "portal.db"
    auth.init_portal(source)
    user, _ = auth.register_user("olduser", "Người dùng cũ", None, auth.USER_GROUPS[0],
                                 PASSWORD, PASSWORD, True, source)
    user_dir = source_dir / "users" / f"u{user.id}"
    draft_path = user_dir / "schedule_input_draft.json"
    monday = "2026-10-19"
    user_dir.mkdir(parents=True)
    draft_path.write_text(json.dumps({
        "schema_version": 1, "settings": {"week_start": monday, "sleep": {"start": "23:00", "end": "05:00"}},
        "fixed_tasks": [{"id": "ft_old", "name": "Old task", "repeat_days": ["mon"], "start": "08:00", "end": "09:00"}],
        "deadline_tasks": [{"id": "dt_old", "name": "Old deadline", "importance": 8,
                            "deadline": f"{monday}T19:00", "remaining_min": 60}],
    }), encoding="utf-8")
    (user_dir / "calendar_colors.json").write_text('{"ft_old":"#187463"}', encoding="utf-8")
    legacy_plan = {
        "id": "old-schedule", "week_start": monday, "version": 2, "complete": True,
        "saved_at": "2026-10-19T01:00:00+00:00", "context": {"tasks": [], "fixed_tasks": [], "active_windows": []},
        "result": {"status": "FEASIBLE", "unscheduled": {}, "chunks": []},
    }
    (user_dir / "schedule_history.json").write_text(
        json.dumps({"schema_version": 1, "schedules": [legacy_plan]}), encoding="utf-8",
    )
    original = draft_path.read_bytes()
    destination = db_path()
    assert migrate(source, source_dir, destination)["draft_candidates"] == 1
    assert not destination.exists()
    imported = migrate(source, source_dir, destination, apply=True)
    assert imported["drafts_imported"] == imported["history_imported"] == 1
    retried = migrate(source, source_dir, destination, apply=True)
    assert retried["drafts_imported"] == retried["history_imported"] == 0
    assert draft_path.read_bytes() == original
    with TestClient(app) as client:
        login = client.post(API + "/auth/login", json={"username": "olduser", "password": PASSWORD})
        assert login.status_code == 200
        draft = client.get(API + "/draft").json()
        assert draft["settings"]["week_start"] == monday
        assert draft["deadline_tasks"][0]["importance"] == "3"
        assert draft["colors"] == {"ft_old": "#187463"}
        assert client.get(API + "/history/old-schedule").json()["record"]["version"] == 2
        manual = client.post(API + "/history/old-schedule/rating", headers={"X-CSRF-Token": login.json()["csrf"]})
        assert manual.status_code == 200, manual.text
        assert client.get(f"{API}/ratings/{manual.json()['schedule_key']}").status_code == 200


def test_move_planned_blocks_preserves_duration_metrics_and_history():
    with TestClient(app) as client:
        headers = register(client, "manual_calendar")
        original_draft = client.get(API + "/draft").json()
        week = (date.fromisoformat(original_draft["settings"]["week_start"]) + timedelta(days=7)).isoformat()
        draft = change(client, headers, original_draft["revision"], action="settings",
                       week_start=week, sleep_start="23:00", sleep_end="07:00")
        assert draft.status_code == 200, draft.text
        draft = change(client, headers, draft.json()["revision"], action="task", fixed=True, fields={
            "name": "Buổi học", "one_off_date": week, "start": "11:00", "end": "12:00",
            "prep_min": 10, "after_min": 15,
        })
        assert draft.status_code == 200, draft.text
        draft = change(client, headers, draft.json()["revision"], action="task", fixed=False, fields={
            "name": "Bài tập", "deadline": week + "T17:00", "remaining_min": 60,
            "chunk_min": 60, "chunk_max": 60, "buffer_min": 10, "mandatory": "Có",
        })
        assert draft.status_code == 200, draft.text
        response = client.post(API + "/plans", headers=headers, json={
            "expected_revision": draft.json()["revision"], "operation_id": str(uuid4()),
        })
        assert response.status_code == 201, response.text
        plan = response.json()
        base = API + "/plans/" + plan["id"]
        deadline = next(e for e in plan["events"] if e["extendedProps"]["kind"] == "deadline")
        selector = deadline["extendedProps"]["planned_move"]
        assert deadline["editable"]
        for rejected_start in (360, 650, 990):
            invalid = client.post(base + "/move", headers=headers, json={
                **selector, "expected_version": plan["version"], "operation_id": str(uuid4()),
                "new_start": rejected_start,
            })
            assert invalid.status_code == 422, invalid.text
        assert client.get(base).json()["version"] == plan["version"]

        new_start = 540 if selector["old_start"] != 540 else 570
        request = {**selector, "expected_version": plan["version"], "operation_id": str(uuid4()), "new_start": new_start}
        move = client.post(base + "/move", headers=headers, json=request)
        assert move.status_code == 200, move.text
        moved = move.json()
        assert moved["version"] == plan["version"] + 1 and moved["manual_adjusted"]
        assert not moved["optimal"] and moved["metrics"]["chunks_total"] == plan["metrics"]["chunks_total"]
        assert moved["metrics"]["min_slack_min"] == 17 * 60 - new_start - 60
        replacement = next(e for e in moved["events"] if e["extendedProps"]["kind"] == "deadline")
        assert replacement["extendedProps"]["planned_move"]["old_start"] == new_start
        assert replacement["end"].endswith(("10:00:00" if new_start == 540 else "10:30:00"))
        assert any(e["start"] == replacement["end"] and not e["editable"]
                   for e in moved["events"] if e["extendedProps"]["kind"] == "reserve")
        assert client.post(base + "/move", headers=headers, json=request).json()["version"] == moved["version"]
        stale = client.post(base + "/move", headers=headers, json={**request, "operation_id": str(uuid4())})
        assert stale.status_code == 409 and stale.json()["code"] == "STALE_VERSION"

        fixed = next(e for e in moved["events"] if e["extendedProps"]["kind"] == "fixed")
        fixed_selector = fixed["extendedProps"]["planned_move"]
        prep = next(e["extendedProps"]["planned_reserve"] for e in moved["events"]
                    if e["extendedProps"].get("reserve_kind") == "prep")
        rejected = client.post(base + "/reserve", headers=headers, json={
            **prep, "expected_version": moved["version"], "minutes": 90, "operation_id": str(uuid4()),
        })
        assert rejected.status_code == 422, rejected.text
        assert client.get(base).json()["version"] == moved["version"]
        overlap = client.post(base + "/move", headers=headers, json={
            **fixed_selector, "expected_version": moved["version"], "new_start": new_start + 65,
            "operation_id": str(uuid4()),
        })
        assert overlap.status_code == 422
        moved_fixed = client.post(base + "/move", headers=headers, json={
            **fixed_selector, "expected_version": moved["version"], "new_start": 780,
            "operation_id": str(uuid4()),
        })
        assert moved_fixed.status_code == 200, moved_fixed.text
        updated = client.get(base).json()
        assert updated["version"] == moved["version"] + 1
        assert {e["start"][-8:] for e in updated["events"] if e["extendedProps"]["kind"] == "reserve"} >= {"12:50:00", "14:00:00"}

        def reserve_event(which):
            return next(e for e in updated["events"] if e["extendedProps"].get("reserve_kind") == which)

        for which, minutes in (("prep", 20), ("after", 25), ("break", 20)):
            body = {**reserve_event(which)["extendedProps"]["planned_reserve"], "expected_version": updated["version"],
                    "minutes": minutes, "operation_id": str(uuid4())}
            resized = client.post(base + "/reserve", headers=headers, json=body)
            assert resized.status_code == 200, resized.text
            assert resized.json()["version"] == updated["version"] + 1
            updated = resized.json()
            assert client.post(base + "/reserve", headers=headers, json=body).json() == updated
        assert reserve_event("prep")["start"].endswith("12:40:00")
        assert reserve_event("prep")["end"].endswith("13:00:00")
        assert reserve_event("after")["start"].endswith("14:00:00")
        assert reserve_event("after")["end"].endswith("14:25:00")
        assert reserve_event("break")["start"] == replacement["end"]
        removed = client.post(base + "/reserve", headers=headers, json={
            **reserve_event("after")["extendedProps"]["planned_reserve"], "expected_version": updated["version"],
            "minutes": 0, "operation_id": str(uuid4()),
        })
        assert removed.status_code == 200, removed.text
        updated = removed.json()
        assert not any(e["extendedProps"].get("reserve_kind") == "after" for e in updated["events"])
        assert client.get(API + "/draft").json()["fixed_tasks"][0]["start"] == "11:00"
        rerun = client.post(API + "/plans", headers=headers, json={
            "expected_revision": updated["draft_revision"], "operation_id": str(uuid4()),
        })
        assert rerun.status_code == 201, rerun.text
        assert rerun.json() == updated
        saved = client.post(base + "/history", headers=headers, json={
            "expected_version": updated["version"], "operation_id": str(uuid4()),
        })
        assert saved.status_code == 201, saved.text
        assert saved.json()["selection"]["manual_adjusted"] is True
        assert saved.json()["result"]["chunks"][0]["start"] == new_start
        assert saved.json()["result"]["chunks"][0]["buffer_end"] == new_start + 80
