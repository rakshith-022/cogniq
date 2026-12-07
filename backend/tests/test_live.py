"""Live invigilation: heartbeat + the teacher's real-time view."""
from datetime import datetime, timedelta, timezone

import main
from database import get_db
import models
from tests.conftest import register_and_login


def _exam(client, teacher_headers, minutes=30):
    now = datetime.now(timezone.utc)
    return client.post("/exams", headers=teacher_headers, json={
        "title": "Live Exam", "duration_minutes": minutes,
        "start_time": (now - timedelta(minutes=1)).isoformat(), "end_time": (now + timedelta(days=1)).isoformat(),
        "questions": [
            {"type": "mcq", "prompt": "q1", "marks": 1, "order_index": 1, "options": ["a", "b"], "correct_option_index": 0},
            {"type": "mcq", "prompt": "q2", "marks": 1, "order_index": 2, "options": ["a", "b"], "correct_option_index": 0},
        ],
    }).json()


def _start(client, exam, student_headers):
    d = client.post(f"/submissions/start/{exam['id']}", headers=student_headers).json()
    return d["submission_id"], d["questions"]


def test_heartbeat_returns_server_side_time_remaining(client, teacher_headers, student_headers):
    exam = _exam(client, teacher_headers, minutes=30)
    sid, qs = _start(client, exam, student_headers)
    r = client.post("/submissions/heartbeat", headers=student_headers,
                    json={"submission_id": sid, "question_id": qs[0]["id"]}).json()
    assert r["ok"] and r["status"] == "in_progress"
    assert 29 * 60 <= r["seconds_remaining"] <= 30 * 60


def test_heartbeat_rejects_someone_elses_submission(client, teacher_headers, student_headers, second_student_headers):
    exam = _exam(client, teacher_headers)
    sid, _ = _start(client, exam, student_headers)
    assert client.post("/submissions/heartbeat", headers=second_student_headers,
                       json={"submission_id": sid}).status_code == 404


def test_teacher_sees_student_online_on_current_question_with_flags(client, teacher_headers, student_headers):
    exam = _exam(client, teacher_headers)
    sid, qs = _start(client, exam, student_headers)
    client.post("/submissions/heartbeat", headers=student_headers, json={"submission_id": sid, "question_id": qs[1]["id"]})
    client.post("/submissions/telemetry", headers=student_headers, json={"submission_id": sid, "events": [
        {"question_id": None, "event_type": "focus_loss", "payload": {}},
        {"question_id": None, "event_type": "focus_loss", "payload": {}},
        {"question_id": None, "event_type": "fullscreen_exit", "payload": {}},
        {"question_id": qs[0]["id"], "event_type": "paste", "payload": {"char_count": 50}},
        {"question_id": qs[0]["id"], "event_type": "keystroke", "payload": {}},          # not a flag
    ]})
    view = client.get(f"/live/{exam['id']}", headers=teacher_headers).json()
    row = view["rows"][0]
    assert row["status"] == "in_progress" and row["presence"] == "online"
    assert row["current_question"] == 2 and row["total_questions"] == 2
    assert row["flags"] == {"focus": 2, "paste": 1, "camera": 0, "fullscreen": 1}
    assert row["flag_total"] == 4 and row["needs_attention"] is True
    assert row["seconds_remaining"] > 0
    assert view["summary"]["in_progress"] == 1 and view["summary"]["online_now"] == 1
    assert view["summary"]["needs_attention"] == 1


def test_presence_degrades_when_heartbeats_stop(client, teacher_headers, student_headers):
    exam = _exam(client, teacher_headers)
    sid, _ = _start(client, exam, student_headers)
    client.post("/submissions/heartbeat", headers=student_headers, json={"submission_id": sid})
    db = next(main.app.dependency_overrides[get_db]())
    sub = db.query(models.Submission).filter(models.Submission.id == sid).first()
    sub.last_seen_at = datetime.utcnow() - timedelta(seconds=200)
    db.commit(); db.close()
    row = client.get(f"/live/{exam['id']}", headers=teacher_headers).json()["rows"][0]
    assert row["presence"] == "offline" and row["seconds_since_seen"] >= 200


def test_finished_students_move_to_submitted(client, teacher_headers, student_headers):
    exam = _exam(client, teacher_headers)
    sid, _ = _start(client, exam, student_headers)
    client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid})
    view = client.get(f"/live/{exam['id']}", headers=teacher_headers).json()
    assert view["rows"][0]["status"] == "submitted" and view["rows"][0]["presence"] is None
    assert view["summary"]["in_progress"] == 0 and view["summary"]["submitted"] == 1


def test_course_enrollment_gives_not_started_count(client, teacher_headers, student_headers, second_student_headers):
    course = client.post("/courses", headers=teacher_headers, json={"name": "C", "code": "C1"}).json()
    client.post(f"/courses/{course['id']}/enroll", headers=teacher_headers,
                json={"emails": ["student@cogniqtest.edu", "student2@cogniqtest.edu"]})
    now = datetime.now(timezone.utc)
    exam = client.post("/exams", headers=teacher_headers, json={
        "title": "Scoped", "duration_minutes": 30, "course_id": course["id"],
        "start_time": (now - timedelta(minutes=1)).isoformat(), "end_time": (now + timedelta(days=1)).isoformat(),
        "questions": [{"type": "mcq", "prompt": "q", "marks": 1, "order_index": 1, "options": ["a", "b"], "correct_option_index": 0}],
    }).json()
    client.post(f"/submissions/start/{exam['id']}", headers=student_headers)
    s = client.get(f"/live/{exam['id']}", headers=teacher_headers).json()["summary"]
    assert s["enrolled"] == 2 and s["started"] == 1 and s["not_started"] == 1


def test_only_the_owning_teacher_can_watch(client, teacher_headers, student_headers):
    exam = _exam(client, teacher_headers)
    other = register_and_login(client, "Other", "other@cogniqtest.edu", "teacher")
    assert client.get(f"/live/{exam['id']}", headers=other).status_code == 404
    assert client.get(f"/live/{exam['id']}", headers=student_headers).status_code == 403
