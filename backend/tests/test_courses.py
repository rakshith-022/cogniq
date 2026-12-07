"""Courses & enrollment: exam visibility scoping."""
from datetime import datetime, timedelta, timezone


def _make_exam(client, teacher_headers, course_id=None):
    now = datetime.now(timezone.utc)
    payload = {
        "title": "Course Test Exam", "duration_minutes": 30, "course_id": course_id,
        "start_time": (now - timedelta(minutes=1)).isoformat(),
        "end_time": (now + timedelta(days=1)).isoformat(),
        "questions": [{"type": "mcq", "prompt": "x", "marks": 1, "order_index": 1,
                       "options": ["a", "b"], "correct_option_index": 0}],
    }
    return client.post("/exams", headers=teacher_headers, json=payload).json()


def test_create_course(client, teacher_headers):
    r = client.post("/courses", headers=teacher_headers,
                     json={"name": "Test Course", "code": "TC101"})
    assert r.status_code == 200
    assert r.json()["student_count"] == 0


def test_enroll_by_email(client, teacher_headers, student_headers):
    course = client.post("/courses", headers=teacher_headers,
                          json={"name": "Test Course", "code": "TC101"}).json()
    r = client.post(f"/courses/{course['id']}/enroll", headers=teacher_headers,
                     json={"emails": ["student@cogniqtest.edu"]})
    result = r.json()
    assert result["enrolled"] == ["student@cogniqtest.edu"]


def test_enroll_unknown_email_reported_not_silently_dropped(client, teacher_headers):
    course = client.post("/courses", headers=teacher_headers,
                          json={"name": "Test Course", "code": "TC101"}).json()
    r = client.post(f"/courses/{course['id']}/enroll", headers=teacher_headers,
                     json={"emails": ["nobody@nowhere.local"]})
    assert r.json()["not_found"] == ["nobody@nowhere.local"]


def test_enrolled_student_sees_scoped_exam(client, teacher_headers, student_headers):
    course = client.post("/courses", headers=teacher_headers,
                          json={"name": "Test Course", "code": "TC101"}).json()
    client.post(f"/courses/{course['id']}/enroll", headers=teacher_headers,
                json={"emails": ["student@cogniqtest.edu"]})
    exam = _make_exam(client, teacher_headers, course_id=course["id"])

    visible = client.get("/exams", headers=student_headers).json()
    assert any(e["id"] == exam["id"] for e in visible)


def test_non_enrolled_student_does_not_see_scoped_exam(client, teacher_headers,
                                                          student_headers, second_student_headers):
    course = client.post("/courses", headers=teacher_headers,
                          json={"name": "Test Course", "code": "TC101"}).json()
    client.post(f"/courses/{course['id']}/enroll", headers=teacher_headers,
                json={"emails": ["student@cogniqtest.edu"]})  # only enroll the first student
    exam = _make_exam(client, teacher_headers, course_id=course["id"])

    visible = client.get("/exams", headers=second_student_headers).json()
    assert not any(e["id"] == exam["id"] for e in visible)

    r = client.get(f"/exams/{exam['id']}", headers=second_student_headers)
    assert r.status_code == 403


def test_ungated_exam_visible_to_everyone(client, teacher_headers, student_headers, second_student_headers):
    exam = _make_exam(client, teacher_headers, course_id=None)
    for headers in (student_headers, second_student_headers):
        visible = client.get("/exams", headers=headers).json()
        assert any(e["id"] == exam["id"] for e in visible)


def test_unenroll_removes_access(client, teacher_headers, student_headers):
    course = client.post("/courses", headers=teacher_headers,
                          json={"name": "Test Course", "code": "TC101"}).json()
    client.post(f"/courses/{course['id']}/enroll", headers=teacher_headers,
                json={"emails": ["student@cogniqtest.edu"]})
    exam = _make_exam(client, teacher_headers, course_id=course["id"])

    # confirm visible first
    visible = client.get("/exams", headers=student_headers).json()
    assert any(e["id"] == exam["id"] for e in visible)

    # find the student's user id via the roster, then unenroll
    roster = client.get(f"/courses/{course['id']}/roster", headers=teacher_headers).json()
    student_id = roster[0]["id"]
    client.delete(f"/courses/{course['id']}/enroll/{student_id}", headers=teacher_headers)

    visible_after = client.get("/exams", headers=student_headers).json()
    assert not any(e["id"] == exam["id"] for e in visible_after)
