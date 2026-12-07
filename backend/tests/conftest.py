"""
COGNIQ - pytest fixtures

Every test gets a completely isolated in-memory SQLite database via FastAPI's
standard `dependency_overrides` mechanism - the app's real `get_db` dependency
is swapped out for one bound to a fresh engine, per test. This is the
supported, documented way to isolate test databases in FastAPI and avoids an
earlier, more fragile approach this project briefly used (deleting and
re-importing `database`/`models` from sys.modules per test): that worked when
a test ran alone but broke under certain orderings once several test files
were collected together, because Python module caching and SQLAlchemy's
declarative class registry aren't designed to be torn down and rebuilt
mid-process. dependency_overrides sidesteps the whole problem - the app,
models, and engine module are only ever imported once, and each test just
gets its own database connection injected into it.

TestClient (httpx under the hood) drives the actual FastAPI app through its
real HTTP interface - these are not unit tests calling functions directly,
they're the same requests a browser would make, going through routing, auth,
and validation exactly as they would in production.
"""
import os
import sys
import pytest

# Cheap password hashing for tests (set BEFORE the app/config is imported).
os.environ.setdefault("BCRYPT_ROUNDS", "4")
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main
import models
from database import Base, get_db


@pytest.fixture(autouse=True)
def _fresh_login_limiter():
    """Failed-login counters are process-wide; reset so tests can't lock each other out."""
    from ratelimit import limiter
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture()
def client():
    """A fresh in-memory database for a single test, wired in via dependency_overrides."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,  # one shared connection, so :memory: persists across requests in this test
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override_get_db
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()
    engine.dispose()


def register_and_login(client, name, email, role, password="testpass123"):
    client.post("/auth/register", json={"name": name, "email": email, "password": password, "role": role})
    r = client.post("/auth/login", data={"username": email, "password": password})
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def teacher_headers(client):
    return register_and_login(client, "Test Teacher", "teacher@cogniqtest.edu", "teacher")


@pytest.fixture()
def student_headers(client):
    return register_and_login(client, "Test Student", "student@cogniqtest.edu", "student")


@pytest.fixture()
def second_student_headers(client):
    return register_and_login(client, "Second Student", "student2@cogniqtest.edu", "student")


@pytest.fixture()
def admin_headers(client):
    """
    Admin accounts can't self-register via the API by design (see
    auth_router.py) - so tests needing one create it directly through the
    ORM, the one legitimate reason to touch the database directly in this
    suite rather than going through HTTP, since there's no HTTP path to do it.
    Uses the SAME overridden session the app itself is using for this test,
    via the dependency_overrides entry set up in the `client` fixture above.
    """
    import auth
    db = next(main.app.dependency_overrides[get_db]())
    user = models.User(
        name="Test Admin", email="admin@cogniqtest.edu",
        hashed_password=auth.hash_password("testpass123"), role=models.Role.admin,
    )
    db.add(user)
    db.commit()
    db.close()
    r = client.post("/auth/login", data={"username": "admin@cogniqtest.edu", "password": "testpass123"})
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
