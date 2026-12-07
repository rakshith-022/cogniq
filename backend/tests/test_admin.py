"""Admin portal: user management, bulk import, audit trail, oversight, system info."""
import io
import csv
from datetime import datetime, timedelta, timezone


def _mk_user(client, admin_headers, email, role="student", name="Some User", password=None):
    body = {"name": name, "email": email, "role": role}
    if password:
        body["password"] = password
    return client.post("/admin/users", headers=admin_headers, json=body)


def test_non_admins_are_blocked_everywhere(client, teacher_headers, student_headers):
    for headers in (teacher_headers, student_headers):
        for method, path in [("get", "/admin/users"), ("get", "/admin/audit"), ("get", "/admin/system"),
                             ("get", "/admin/exams"), ("get", "/admin/stats"), ("post", "/admin/users")]:
            r = getattr(client, method)(path, headers=headers)
            assert r.status_code == 403, (method, path)


def test_create_user_generates_one_time_temp_password(client, admin_headers):
    r = _mk_user(client, admin_headers, "newteacher@cogniqtest.edu", role="teacher")
    assert r.status_code == 200
    temp = r.json()["temporary_password"]
    assert temp and len(temp) >= 8
    assert client.post("/auth/login", data={"username": "newteacher@cogniqtest.edu", "password": temp}).status_code == 200
    # the listing never exposes a password
    items = client.get("/admin/users", headers=admin_headers, params={"q": "newteacher"}).json()["items"]
    assert "temporary_password" not in items[0]


def test_create_user_validation(client, admin_headers):
    assert _mk_user(client, admin_headers, "a@cogniqtest.edu").status_code == 200
    assert _mk_user(client, admin_headers, "a@cogniqtest.edu").status_code == 400              # duplicate
    assert _mk_user(client, admin_headers, "b@cogniqtest.edu", password="short").status_code == 400
    assert _mk_user(client, admin_headers, "c@cogniqtest.edu", role="superuser").status_code == 400


def test_user_list_pagination_and_search(client, admin_headers):
    for i in range(7):
        _mk_user(client, admin_headers, f"page{i}@cogniqtest.edu", name=f"Pager {i}")
    _mk_user(client, admin_headers, "needle@cogniqtest.edu", name="Unique Needle")

    page1 = client.get("/admin/users", headers=admin_headers, params={"q": "page", "page_size": 3}).json()
    assert page1["total"] == 7 and page1["pages"] == 3 and len(page1["items"]) == 3
    page3 = client.get("/admin/users", headers=admin_headers, params={"q": "page", "page_size": 3, "page": 3}).json()
    assert len(page3["items"]) == 1
    found = client.get("/admin/users", headers=admin_headers, params={"q": "Needle"}).json()
    assert [u["email"] for u in found["items"]] == ["needle@cogniqtest.edu"]
    teachers = client.get("/admin/users", headers=admin_headers, params={"role": "teacher"}).json()
    assert all(u["role"] == "teacher" for u in teachers["items"])


def test_reset_password(client, admin_headers):
    uid = _mk_user(client, admin_headers, "forgot@cogniqtest.edu", password="original-pass1").json()["id"]
    r = client.post(f"/admin/users/{uid}/reset-password", headers=admin_headers, json={})
    temp = r.json()["temporary_password"]
    assert client.post("/auth/login", data={"username": "forgot@cogniqtest.edu", "password": "original-pass1"}).status_code == 401
    assert client.post("/auth/login", data={"username": "forgot@cogniqtest.edu", "password": temp}).status_code == 200
    assert client.post(f"/admin/users/{uid}/reset-password", headers=admin_headers,
                       json={"new_password": "tiny"}).status_code == 400


def test_change_role_and_self_protection(client, admin_headers):
    uid = _mk_user(client, admin_headers, "promote@cogniqtest.edu").json()["id"]
    assert client.post(f"/admin/users/{uid}/role", headers=admin_headers, json={"role": "teacher"}).status_code == 200
    role = client.get("/admin/users", headers=admin_headers, params={"q": "promote"}).json()["items"][0]["role"]
    assert role == "teacher"
    me = client.get("/admin/users", headers=admin_headers, params={"role": "admin"}).json()["items"][0]["id"]
    assert client.post(f"/admin/users/{me}/role", headers=admin_headers, json={"role": "student"}).status_code == 400


def _csv(rows, header=("name", "email", "role", "password")):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return {"file": ("users.csv", buf.getvalue(), "text/csv")}


def test_bulk_import_handles_good_and_bad_rows(client, admin_headers):
    _mk_user(client, admin_headers, "exists@cogniqtest.edu")
    files = _csv([
        ("Ann Student", "ann@cogniqtest.edu", "", ""),                      # generated password, default role
        ("Bob Student", "bob@cogniqtest.edu", "student", "chosen-pass99"),   # chosen password
        ("Bad Email", "not-an-email", "", ""),
        ("Dup One", "ann@cogniqtest.edu", "", ""),                          # duplicate within file
        ("Already Here", "exists@cogniqtest.edu", "", ""),                  # already registered
        ("Wrong Role", "wr@cogniqtest.edu", "admin", ""),                   # admin not allowed via CSV
        ("Short Pw", "sp@cogniqtest.edu", "", "abc"),
    ])
    r = client.post("/admin/users/import", headers=admin_headers, files=files)
    assert r.status_code == 200
    body = r.json()
    created = {c["email"]: c for c in body["created"]}
    assert set(created) == {"ann@cogniqtest.edu", "bob@cogniqtest.edu"}
    assert created["ann@cogniqtest.edu"]["temporary_password"]          # generated -> returned once
    assert created["bob@cogniqtest.edu"]["temporary_password"] is None  # chosen -> never echoed back
    reasons = {s["email"]: s["reason"] for s in body["skipped"]}
    assert "invalid email" in reasons["not-an-email"]
    assert "duplicate" in reasons["ann@cogniqtest.edu"]
    assert "already registered" in reasons["exists@cogniqtest.edu"]
    assert "role" in reasons["wr@cogniqtest.edu"]
    assert "password" in reasons["sp@cogniqtest.edu"]
    # the created accounts really work
    assert client.post("/auth/login", data={"username": "bob@cogniqtest.edu", "password": "chosen-pass99"}).status_code == 200
    assert client.post("/auth/login", data={"username": "ann@cogniqtest.edu",
                                            "password": created["ann@cogniqtest.edu"]["temporary_password"]}).status_code == 200


def test_bulk_import_rejects_bad_files(client, admin_headers):
    assert client.post("/admin/users/import", headers=admin_headers,
                       files={"file": ("x.txt", "hello", "text/plain")}).status_code == 400
    assert client.post("/admin/users/import", headers=admin_headers,
                       files=_csv([("A", "a@cogniqtest.edu")], header=("name", "mail"))).status_code == 400


def test_admin_actions_are_audited(client, admin_headers):
    uid = _mk_user(client, admin_headers, "audited@cogniqtest.edu").json()["id"]
    client.post(f"/admin/users/{uid}/reset-password", headers=admin_headers, json={})
    client.post(f"/admin/users/{uid}/active", headers=admin_headers, params={"active": False})
    log = client.get("/admin/audit", headers=admin_headers, params={"action": "user."}).json()
    actions = [e["action"] for e in log["items"]]
    for expected in ("user.created", "user.password_reset", "user.deactivated"):
        assert expected in actions
    assert all(e["actor"] == "admin@cogniqtest.edu" for e in log["items"])
    # filter by actor
    by_actor = client.get("/admin/audit", headers=admin_headers, params={"q": "nobody-like-this"}).json()
    assert by_actor["total"] == 0
    # newest first
    ids = [e["id"] for e in log["items"]]
    assert ids == sorted(ids, reverse=True)


def test_teacher_actions_land_in_audit_log(client, admin_headers, teacher_headers, student_headers):
    now = datetime.now(timezone.utc)
    exam = client.post("/exams", headers=teacher_headers, json={
        "title": "Audited Exam", "duration_minutes": 30,
        "start_time": (now - timedelta(minutes=1)).isoformat(), "end_time": (now + timedelta(days=1)).isoformat(),
        "questions": [{"type": "mcq", "prompt": "q", "marks": 1, "order_index": 1, "options": ["a", "b"], "correct_option_index": 0}],
    }).json()
    client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": True})
    actions = {e["action"] for e in client.get("/admin/audit", headers=admin_headers, params={"page_size": 100}).json()["items"]}
    assert {"exam.created", "results.published"} <= actions


def test_admin_exam_overview(client, admin_headers, teacher_headers, student_headers):
    now = datetime.now(timezone.utc)
    payload = {"duration_minutes": 30, "questions": []}
    client.post("/exams", headers=teacher_headers, json={**payload, "title": "Open now",
                "start_time": (now - timedelta(hours=1)).isoformat(), "end_time": (now + timedelta(hours=1)).isoformat()})
    client.post("/exams", headers=teacher_headers, json={**payload, "title": "Later",
                "start_time": (now + timedelta(days=1)).isoformat(), "end_time": (now + timedelta(days=2)).isoformat()})
    items = {e["title"]: e for e in client.get("/admin/exams", headers=admin_headers).json()["items"]}
    assert items["Open now"]["state"] == "open"
    assert items["Later"]["state"] == "upcoming"
    assert items["Open now"]["teacher"] == "Test Teacher"


def test_system_info_shape(client, admin_headers):
    info = client.get("/admin/system", headers=admin_headers).json()
    assert info["database"]["dialect"] == "sqlite"
    assert info["code_execution"]["max_concurrent_runs"] >= 1
    assert any(l["key"] == "python" for l in info["code_execution"]["languages"])
    assert info["security"]["min_password_length"] >= 8
    assert info["counts"]["users"] >= 1
    assert info["uptime_seconds"] >= 0


def test_health_and_readiness(client):
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/ready").status_code in (200, 503)
