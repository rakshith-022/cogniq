"""Auth: registration, login, role enforcement, account deactivation."""


def test_register_and_login(client):
    r = client.post("/auth/register", json={
        "name": "Alice", "email": "alice@cogniqtest.edu", "password": "pw123456", "role": "student",
    })
    assert r.status_code == 200

    r = client.post("/auth/login", data={"username": "alice@cogniqtest.edu", "password": "pw123456"})
    assert r.status_code == 200
    assert "access_token" in r.json()


def test_login_wrong_password_rejected(client):
    client.post("/auth/register", json={
        "name": "Bob", "email": "bob@cogniqtest.edu", "password": "correct-pw", "role": "student",
    })
    r = client.post("/auth/login", data={"username": "bob@cogniqtest.edu", "password": "wrong-pw"})
    assert r.status_code == 401


def test_duplicate_email_rejected(client):
    payload = {"name": "Carl", "email": "carl@cogniqtest.edu", "password": "pw123456", "role": "student"}
    assert client.post("/auth/register", json=payload).status_code == 200
    assert client.post("/auth/register", json=payload).status_code == 400


def test_cannot_self_register_as_admin(client):
    r = client.post("/auth/register", json={
        "name": "Hacker", "email": "hacker@cogniqtest.edu", "password": "pw123456", "role": "admin",
    })
    assert r.status_code == 400


def test_student_cannot_access_teacher_endpoints(client, student_headers):
    r = client.post("/exams", headers=student_headers, json={
        "title": "x", "duration_minutes": 30,
        "start_time": "2026-01-01T00:00:00Z", "end_time": "2026-01-02T00:00:00Z",
        "questions": [],
    })
    assert r.status_code == 403


def test_teacher_cannot_access_student_endpoints(client, teacher_headers):
    r = client.post("/submissions/start/1", headers=teacher_headers)
    assert r.status_code == 403


def test_teacher_cannot_access_admin_endpoints(client, teacher_headers):
    r = client.get("/admin/stats", headers=teacher_headers)
    assert r.status_code == 403


def test_unauthenticated_request_rejected(client):
    r = client.get("/exams")
    assert r.status_code == 401


def test_deactivated_account_blocked_at_login(client, admin_headers):
    """An admin deactivating a user must actually prevent that user logging in again."""
    reg = client.post("/auth/register", json={
        "name": "ToDeactivate", "email": "todeactivate@cogniqtest.edu", "password": "pw123456", "role": "teacher",
    })
    user_id = reg.json()["id"]

    r = client.post(f"/admin/users/{user_id}/active", headers=admin_headers, params={"active": False})
    assert r.status_code == 200
    assert r.json()["is_active"] is False

    r = client.post("/auth/login", data={"username": "todeactivate@cogniqtest.edu", "password": "pw123456"})
    assert r.status_code == 403
