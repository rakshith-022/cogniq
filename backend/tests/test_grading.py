"""Exam creation and grading: MCQ, subjective (semantic), and coding."""
from datetime import datetime, timedelta, timezone


def _exam_window():
    now = datetime.now(timezone.utc)
    return (now - timedelta(minutes=2)).isoformat(), (now + timedelta(days=1)).isoformat()


def _create_full_exam(client, teacher_headers):
    start, end = _exam_window()
    payload = {
        "title": "Grading Test Exam",
        "duration_minutes": 30,
        "start_time": start, "end_time": end,
        "questions": [
            {"type": "mcq", "prompt": "2+2?", "marks": 2, "order_index": 1,
             "options": ["3", "4", "5"], "correct_option_index": 1},
            {"type": "subjective", "prompt": "Explain the difference between a process and a thread.", "marks": 5, "order_index": 2,
             "reference_answers": ["A process is an independent program with its own memory space, "
                                    "while a thread is a lighter unit of execution that runs inside a "
                                    "process and shares memory with other threads in that process."]},
            {"type": "coding", "prompt": "Print double the input.", "marks": 5, "order_index": 3,
             "language": "python", "starter_code": "n = int(input())\n",
             "test_cases": [{"input": "3", "expected_output": "6"}, {"input": "0", "expected_output": "0"}]},
        ],
    }
    r = client.post("/exams", headers=teacher_headers, json=payload)
    assert r.status_code == 200
    return r.json()


def test_create_exam_with_all_question_types(client, teacher_headers):
    exam = _create_full_exam(client, teacher_headers)
    assert exam["id"] > 0
    assert exam["start_time"].endswith("Z")  # the timezone fix - regression guard


def test_mcq_grading_correct_and_incorrect(client, teacher_headers, student_headers):
    exam = _create_full_exam(client, teacher_headers)
    d = client.post(f"/submissions/start/{exam['id']}", headers=student_headers).json()
    sid = d["submission_id"]
    mcq = next(q for q in d["questions"] if q["type"] == "mcq")

    client.post("/submissions/answer", headers=student_headers,
                json={"question_id": mcq["id"], "selected_option_index": 1})  # correct
    r = client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid})
    assert r.status_code == 200

    # results are gated behind publish - check via teacher roster instead of student view
    client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": True})
    detail = client.get(f"/submissions/{sid}", headers=student_headers).json()
    mcq_result = next(q for q in detail["per_question"] if q["question_id"] == mcq["id"])
    assert mcq_result["awarded_marks"] == 2.0


def test_semantic_grading_gives_partial_credit_for_paraphrase(client, teacher_headers, student_headers):
    exam = _create_full_exam(client, teacher_headers)
    d = client.post(f"/submissions/start/{exam['id']}", headers=student_headers).json()
    sid = d["submission_id"]
    subj = next(q for q in d["questions"] if q["type"] == "subjective")

    # Deliberately different wording, same rough idea - should NOT need exact match
    client.post("/submissions/answer", headers=student_headers, json={
        "question_id": subj["id"],
        "answer_text": "A process runs independently with its own private memory, whereas a thread "
                        "lives inside a process and shares that process's memory with sibling threads.",
    })
    client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid})
    client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": True})

    detail = client.get(f"/submissions/{sid}", headers=student_headers).json()
    subj_result = next(q for q in detail["per_question"] if q["question_id"] == subj["id"])
    assert subj_result["awarded_marks"] > 0  # exact-match grading would give this zero


def test_coding_grading_runs_real_code(client, teacher_headers, student_headers):
    exam = _create_full_exam(client, teacher_headers)
    d = client.post(f"/submissions/start/{exam['id']}", headers=student_headers).json()
    sid = d["submission_id"]
    code_q = next(q for q in d["questions"] if q["type"] == "coding")

    correct_code = "n = int(input())\nprint(n * 2)"
    client.post("/submissions/answer", headers=student_headers,
                json={"question_id": code_q["id"], "answer_text": correct_code, "language": "python"})
    client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid})
    client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": True})

    detail = client.get(f"/submissions/{sid}", headers=student_headers).json()
    code_result = next(q for q in detail["per_question"] if q["question_id"] == code_q["id"])
    assert code_result["awarded_marks"] == 5.0  # both test cases pass


def test_coding_grading_partial_credit_for_partially_correct_code(client, teacher_headers, student_headers):
    exam = _create_full_exam(client, teacher_headers)
    d = client.post(f"/submissions/start/{exam['id']}", headers=student_headers).json()
    sid = d["submission_id"]
    code_q = next(q for q in d["questions"] if q["type"] == "coding")

    # Passes only the n=0 case, fails n=3 (off-by-one style bug)
    buggy_code = "n = int(input())\nprint(n * 2 if n == 0 else 0)"
    client.post("/submissions/answer", headers=student_headers,
                json={"question_id": code_q["id"], "answer_text": buggy_code, "language": "python"})
    client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid})
    client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": True})

    detail = client.get(f"/submissions/{sid}", headers=student_headers).json()
    code_result = next(q for q in detail["per_question"] if q["question_id"] == code_q["id"])
    assert 0 < code_result["awarded_marks"] < 5.0


def test_finalize_rejects_double_submission(client, teacher_headers, student_headers):
    exam = _create_full_exam(client, teacher_headers)
    d = client.post(f"/submissions/start/{exam['id']}", headers=student_headers).json()
    sid = d["submission_id"]
    r1 = client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid})
    assert r1.status_code == 200
    r2 = client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid})
    assert r2.status_code == 400


def test_cannot_start_exam_before_its_window_opens(client, teacher_headers, student_headers):
    now = datetime.now(timezone.utc)
    payload = {
        "title": "Future Exam", "duration_minutes": 30,
        "start_time": (now + timedelta(days=1)).isoformat(),
        "end_time": (now + timedelta(days=2)).isoformat(),
        "questions": [{"type": "mcq", "prompt": "x", "marks": 1, "order_index": 1,
                       "options": ["a", "b"], "correct_option_index": 0}],
    }
    exam = client.post("/exams", headers=teacher_headers, json=payload).json()
    r = client.post(f"/submissions/start/{exam['id']}", headers=student_headers)
    assert r.status_code == 403


def test_cannot_start_exam_after_its_window_closes(client, teacher_headers, student_headers):
    now = datetime.now(timezone.utc)
    payload = {
        "title": "Past Exam", "duration_minutes": 30,
        "start_time": (now - timedelta(days=2)).isoformat(),
        "end_time": (now - timedelta(days=1)).isoformat(),
        "questions": [{"type": "mcq", "prompt": "x", "marks": 1, "order_index": 1,
                       "options": ["a", "b"], "correct_option_index": 0}],
    }
    exam = client.post("/exams", headers=teacher_headers, json=payload).json()
    r = client.post(f"/submissions/start/{exam['id']}", headers=student_headers)
    assert r.status_code == 403
