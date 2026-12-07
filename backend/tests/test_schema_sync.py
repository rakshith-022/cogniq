"""Schema sync: upgrading a database created by an older version of the code."""
import sqlite3
from datetime import datetime

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

import models
import schema_sync
from database import Base

OLD_EXAMS_DDL = """CREATE TABLE exams (
  id INTEGER PRIMARY KEY, title VARCHAR NOT NULL, description TEXT, teacher_id INTEGER NOT NULL,
  duration_minutes INTEGER, start_time DATETIME NOT NULL, end_time DATETIME NOT NULL,
  borderline_low FLOAT, borderline_high FLOAT, created_at DATETIME,
  shuffle_questions BOOLEAN, results_released BOOLEAN, telemetry_retention_days INTEGER)"""   # no course_id, no is_practice


def _old_db(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute(OLD_EXAMS_DDL)
    con.execute("INSERT INTO exams (id, title, teacher_id, duration_minutes, start_time, end_time) "
                "VALUES (1, 'Legacy exam', 1, 60, '2026-01-01 00:00:00', '2026-01-02 00:00:00')")
    con.commit()
    con.close()
    return create_engine(f"sqlite:///{path}")


def test_missing_columns_are_added_and_orm_works(tmp_path):
    engine = _old_db(tmp_path)
    Base.metadata.create_all(bind=engine)          # makes the other tables, skips 'exams'
    actions = schema_sync.sync_schema(engine, Base.metadata)

    cols = {c["name"] for c in inspect(engine).get_columns("exams")}
    assert {"course_id", "is_practice"} <= cols
    assert any("exams.course_id" in a for a in actions)

    db = sessionmaker(bind=engine)()
    db.add(models.Exam(title="New", teacher_id=1, start_time=datetime(2026, 1, 1), end_time=datetime(2026, 1, 2)))
    db.commit()                                     # this INSERT failed before the fix
    assert db.query(models.Exam).count() == 2
    db.close()


def test_existing_rows_get_sensible_defaults(tmp_path):
    engine = _old_db(tmp_path)
    Base.metadata.create_all(bind=engine)
    schema_sync.sync_schema(engine, Base.metadata)
    with engine.connect() as conn:
        value = conn.execute(text("SELECT is_practice FROM exams WHERE id = 1")).scalar()
    assert value in (0, False)        # default applied, not NULL


def test_sync_is_idempotent(tmp_path):
    engine = _old_db(tmp_path)
    Base.metadata.create_all(bind=engine)
    schema_sync.sync_schema(engine, Base.metadata)
    assert schema_sync.sync_schema(engine, Base.metadata) == []


def test_missing_indexes_created_on_existing_tables(tmp_path):
    engine = _old_db(tmp_path)
    Base.metadata.create_all(bind=engine)
    schema_sync.sync_schema(engine, Base.metadata)
    names = {i["name"] for i in inspect(engine).get_indexes("exams")}
    assert "ix_exams_teacher_id" in names


def test_fresh_database_needs_no_sync(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    Base.metadata.create_all(bind=engine)
    assert schema_sync.sync_schema(engine, Base.metadata) == []
