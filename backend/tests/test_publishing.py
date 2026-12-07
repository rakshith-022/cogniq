"""Result publishing: scores/dependency data hidden from students until a teacher releases them."""
from datetime import datetime, timedelta, timezone


def _submit_exam(client, teacher_headers, student_headers, is_practice=False):
    now = datetime.now(timezone.utc)
    payload = {
        "title": "Publish Test Exam", "duration_minutes": 30, "is_practice": is_practice,
        "start_time": (now - timedelta(minutes=1)).isoformat(),
        "end_time": (now + timedelta(days=1)).isoformat(),
        "questions": [{"type": "mcq", "prompt": "x", "marks": 1, "order_index": 1,
                       "options": ["a", "b"], "correct_option_index": 0}],
    }
    exam = client.post("/exams", headers=teacher_headers, json=payload).json()
    d = client.post(f"/submissions/start/{exam['id']}", headers=student_headers).json()
    sid = d["submission_id"]
    mcq = d["questions"][0]
    client.post("/submissions/answer", headers=student_headers,
                json={"question_id": mcq["id"], "selected_option_index": 0})
    finalize = client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid}).json()
    return exam, sid, finalize


def test_new_exam_defaults_to_not_released(client, teacher_headers):
    now = datetime.now(timezone.utc)
    exam = client.post("/exams", headers=teacher_headers, json={
        "title": "x", "duration_minutes": 30,
        "start_time": now.isoformat(), "end_time": (now + timedelta(days=1)).isoformat(),
        "questions": [],
    }).json()
    assert exam["results_released"] is False


def test_score_hidden_immediately_after_submit(client, teacher_headers, student_headers):
    exam, sid, finalize = _submit_exam(client, teacher_headers, student_headers)
    assert finalize["results_released"] is False
    assert finalize["total_score"] is None
    assert finalize["dependency_score"] is None


def test_score_hidden_in_my_submissions_until_published(client, teacher_headers, student_headers):
    exam, sid, _ = _submit_exam(client, teacher_headers, student_headers)
    mine = client.get("/submissions/mine", headers=student_headers).json()
    this_sub = next(s for s in mine if s["id"] == sid)
    assert this_sub["status"] == "pending_release"
    assert this_sub["total_score"] is None


def test_teacher_always_sees_real_scores_regardless_of_publish_status(client, teacher_headers, student_headers):
    exam, sid, _ = _submit_exam(client, teacher_headers, student_headers)
    roster = client.get(f"/analytics/exam/{exam['id']}/roster", headers=teacher_headers).json()
    row = next(r for r in roster["rows"] if r["submission_id"] == sid)
    assert row["total_score"] is not None


def test_publish_reveals_score_to_student(client, teacher_headers, student_headers):
    exam, sid, _ = _submit_exam(client, teacher_headers, student_headers)
    r = client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": True})
    assert r.json()["results_released"] is True

    mine = client.get("/submissions/mine", headers=student_headers).json()
    this_sub = next(s for s in mine if s["id"] == sid)
    assert this_sub["status"] == "submitted"
    assert this_sub["total_score"] is not None


def test_unpublish_hides_score_again(client, teacher_headers, student_headers):
    exam, sid, _ = _submit_exam(client, teacher_headers, student_headers)
    client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": True})
    client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": False})

    mine = client.get("/submissions/mine", headers=student_headers).json()
    this_sub = next(s for s in mine if s["id"] == sid)
    assert this_sub["status"] == "pending_release"


def test_practice_mode_shows_results_immediately_regardless_of_publish(client, teacher_headers, student_headers):
    exam, sid, finalize = _submit_exam(client, teacher_headers, student_headers, is_practice=True)
    assert finalize["results_released"] is True
    assert finalize["total_score"] is not None


def test_other_teacher_cannot_publish_someone_elses_exam(client, teacher_headers, student_headers):
    from tests.conftest import register_and_login
    exam, sid, _ = _submit_exam(client, teacher_headers, student_headers)
    other_teacher = register_and_login(client, "Other Teacher", "other@cogniqtest.edu", "teacher")
    r = client.post(f"/exams/{exam['id']}/publish", headers=other_teacher, params={"released": True})
    assert r.status_code == 404
