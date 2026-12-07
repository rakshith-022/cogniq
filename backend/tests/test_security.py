"""Login hardening, password policy, audit of auth events."""
import config
from tests.conftest import register_and_login


def _bad_login(client, email="victim@cogniqtest.edu", pw="wrong-password"):
    return client.post("/auth/login", data={"username": email, "password": pw})


def test_short_password_rejected_at_registration(client):
    r = client.post("/auth/register", json={"name": "A", "email": "a@cogniqtest.edu", "password": "short", "role": "student"})
    assert r.status_code == 400


def test_lockout_after_repeated_failures(client):
    client.post("/auth/register", json={"name": "V", "email": "victim@cogniqtest.edu", "password": "correct-horse", "role": "student"})
    for _ in range(config.LOGIN_MAX_ATTEMPTS):
        assert _bad_login(client).status_code == 401
    r = _bad_login(client)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0
    # even the CORRECT password is refused while locked out
    assert _bad_login(client, pw="correct-horse").status_code == 429


def test_successful_login_clears_failure_count(client):
    client.post("/auth/register", json={"name": "V", "email": "victim@cogniqtest.edu", "password": "correct-horse", "role": "student"})
    for _ in range(config.LOGIN_MAX_ATTEMPTS - 1):
        _bad_login(client)
    assert _bad_login(client, pw="correct-horse").status_code == 200
    for _ in range(config.LOGIN_MAX_ATTEMPTS - 1):
        assert _bad_login(client).status_code == 401     # counter restarted, no lockout yet


def test_lockout_is_per_account_not_global(client):
    client.post("/auth/register", json={"name": "V", "email": "victim@cogniqtest.edu", "password": "correct-horse", "role": "student"})
    client.post("/auth/register", json={"name": "O", "email": "other@cogniqtest.edu", "password": "another-pass1", "role": "student"})
    for _ in range(config.LOGIN_MAX_ATTEMPTS):
        _bad_login(client)
    assert _bad_login(client).status_code == 429
    assert _bad_login(client, email="other@cogniqtest.edu", pw="another-pass1").status_code == 200


def test_change_password_flow(client):
    headers = register_and_login(client, "P", "pw@cogniqtest.edu", "student", password="old-password1")
    assert client.post("/auth/change-password", headers=headers,
                       json={"current_password": "WRONG", "new_password": "new-password1"}).status_code == 400
    assert client.post("/auth/change-password", headers=headers,
                       json={"current_password": "old-password1", "new_password": "short"}).status_code == 400
    assert client.post("/auth/change-password", headers=headers,
                       json={"current_password": "old-password1", "new_password": "old-password1"}).status_code == 400
    assert client.post("/auth/change-password", headers=headers,
                       json={"current_password": "old-password1", "new_password": "new-password1"}).status_code == 200
    assert client.post("/auth/login", data={"username": "pw@cogniqtest.edu", "password": "old-password1"}).status_code == 401
    assert client.post("/auth/login", data={"username": "pw@cogniqtest.edu", "password": "new-password1"}).status_code == 200


def test_teacher_self_registration_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(config, "ALLOW_TEACHER_SELF_REGISTRATION", False)
    r = client.post("/auth/register", json={"name": "T", "email": "t@cogniqtest.edu", "password": "password123", "role": "teacher"})
    assert r.status_code == 403
    r = client.post("/auth/register", json={"name": "S", "email": "s@cogniqtest.edu", "password": "password123", "role": "student"})
    assert r.status_code == 200      # students unaffected


def test_auth_events_are_audited(client, admin_headers):
    client.post("/auth/register", json={"name": "V", "email": "victim@cogniqtest.edu", "password": "correct-horse", "role": "student"})
    _bad_login(client)
    client.post("/auth/login", data={"username": "victim@cogniqtest.edu", "password": "correct-horse"})
    entries = client.get("/admin/audit", headers=admin_headers, params={"action": "login"}).json()["items"]
    actions = {e["action"] for e in entries}
    assert {"login.failed", "login.success"} <= actions
