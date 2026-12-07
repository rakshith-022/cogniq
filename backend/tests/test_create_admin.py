"""The CLI helper that creates the first real admin on a fresh deployment."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import auth
import models
from create_admin import create_admin
from database import Base


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_creates_a_working_admin(db):
    assert create_admin(db, "Boss@College.edu", "The Boss", "a-strong-password") == "created"
    u = db.query(models.User).filter(models.User.email == "boss@college.edu").one()   # email normalised
    assert u.role == models.Role.admin and u.is_active
    assert auth.verify_password("a-strong-password", u.hashed_password)


def test_promotes_and_reactivates_an_existing_user(db):
    db.add(models.User(name="T", email="t@college.edu", hashed_password=auth.hash_password("old-password-1"),
                       role=models.Role.teacher, is_active=False))
    db.commit()
    assert create_admin(db, "t@college.edu", "T", "new-password-1") == "promoted"
    u = db.query(models.User).one()
    assert u.role == models.Role.admin and u.is_active
    assert auth.verify_password("new-password-1", u.hashed_password)


def test_rejects_weak_password(db):
    with pytest.raises(ValueError):
        create_admin(db, "x@college.edu", "X", "short")
    assert db.query(models.User).count() == 0
