"""The changes made so the system holds up under load."""
import threading

from sqlalchemy import create_engine, inspect

from database import Base
import models
from services import code_runner, peer_similarity
from tests.test_live import _exam, _start


def test_telemetry_bulk_insert_stores_every_event(client, teacher_headers, student_headers, admin_headers):
    exam = _exam(client, teacher_headers)
    sid, qs = _start(client, exam, student_headers)
    events = [{"question_id": qs[0]["id"], "event_type": "keystroke", "payload": {}} for _ in range(500)]
    r = client.post("/submissions/telemetry", headers=student_headers, json={"submission_id": sid, "events": events})
    assert r.status_code == 200 and r.json()["received"] == 500
    assert client.get("/admin/system", headers=admin_headers).json()["counts"]["telemetry_events"] == 500


def test_oversized_telemetry_batch_is_refused(client, teacher_headers, student_headers):
    exam = _exam(client, teacher_headers)
    sid, qs = _start(client, exam, student_headers)
    events = [{"question_id": None, "event_type": "keystroke", "payload": {}} for _ in range(1001)]
    assert client.post("/submissions/telemetry", headers=student_headers,
                       json={"submission_id": sid, "events": events}).status_code == 413


def test_grouped_feature_aggregation_still_scores_correctly(client, teacher_headers, student_headers):
    """Regression guard for the per-question event grouping in finalize."""
    exam = _exam(client, teacher_headers)
    sid, qs = _start(client, exam, student_headers)
    client.post("/submissions/telemetry", headers=student_headers, json={"submission_id": sid, "events": [
        {"question_id": qs[0]["id"], "event_type": "paste", "payload": {"char_count": 300}},
        {"question_id": None, "event_type": "fullscreen_exit", "payload": {}},
    ]})
    client.post("/submissions/finalize", headers=student_headers, json={"submission_id": sid})
    client.post(f"/exams/{exam['id']}/publish", headers=teacher_headers, params={"released": True})
    detail = client.get(f"/submissions/{sid}", headers=student_headers).json()
    q1 = next(q for q in detail["per_question"] if q["question_id"] == qs[0]["id"])
    q2 = next(q for q in detail["per_question"] if q["question_id"] == qs[1]["id"])
    assert q1["dependency_breakdown"]["paste_ratio"] > 0          # its own paste event counted
    assert q2["dependency_breakdown"]["paste_ratio"] == 0         # ...and not leaked onto question 2
    assert q2["dependency_breakdown"]["proctor_anomaly"] > 0      # session-wide event applies to every question


def test_precomputed_fingerprints_give_same_answers_as_pairwise(client):
    original = "def total(xs):\n    result = 0\n    for x in xs:\n        result += x\n    return result\n" * 2
    renamed = original.replace("result", "acc").replace("total", "add_up").replace("xs", "items")
    different = "import math\nprint(math.sqrt(16))\nprint(sum(range(100)))\nprint('unrelated program here')\n" * 2
    entries = [{"submission_id": i, "student_name": n, "answer_text": t}
               for i, (n, t) in enumerate([("A", original), ("B", renamed), ("C", different)])]
    pairs = peer_similarity.analyse_question(1, "coding", entries)
    flagged = {(p["a_student"], p["b_student"]) for p in pairs}
    assert flagged == {("A", "B")}
    expected = peer_similarity.code_similarity(original, renamed)
    assert abs(pairs[0]["similarity"] - round(expected, 3)) < 0.002


def test_code_runner_queues_then_reports_busy(monkeypatch):
    monkeypatch.setattr(code_runner, "_exec_slots", threading.BoundedSemaphore(1))
    tc = [{"input": "", "expected_output": "1"}]
    code_runner._exec_slots.acquire()                     # simulate a run already in progress
    busy = code_runner.run_against_tests("print(1)", "python", tc, wait_seconds=0.2)
    assert "busy" in busy["error"] and busy["passed"] == 0
    code_runner._exec_slots.release()
    ok = code_runner.run_against_tests("print(1)", "python", tc, wait_seconds=5)
    assert ok["passed"] == 1


def test_code_runner_slot_released_after_failure(monkeypatch):
    monkeypatch.setattr(code_runner, "_exec_slots", threading.BoundedSemaphore(1))
    code_runner.run_against_tests("this is not python (", "python", [{"input": "", "expected_output": "x"}], wait_seconds=5)
    assert code_runner._exec_slots.acquire(timeout=1)      # would hang/fail if the slot leaked
    code_runner._exec_slots.release()


def test_bank_pagination(client, teacher_headers):
    for i in range(5):
        client.post("/bank", headers=teacher_headers, json={"topic": "Paging", "type": "mcq", "prompt": f"q{i}",
                                                           "options": ["a", "b"], "correct_option_index": 0})
    first = client.get("/bank", headers=teacher_headers, params={"topic": "Paging", "limit": 2}).json()
    second = client.get("/bank", headers=teacher_headers, params={"topic": "Paging", "limit": 2, "offset": 2}).json()
    assert len(first) == 2 and len(second) == 2
    assert {i["id"] for i in first}.isdisjoint({i["id"] for i in second})


def test_hot_columns_are_indexed(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'idx.db'}")
    Base.metadata.create_all(bind=engine)
    names = lambda t: {i["name"] for i in inspect(engine).get_indexes(t)}
    assert "ix_telemetry_events_submission_id" in names("telemetry_events")
    assert "ix_submissions_exam_id" in names("submissions")
    assert "ix_submissions_student_id" in names("submissions")
    assert "ix_answer_attempts_submission_id" in names("answer_attempts")
    assert "ix_enrollments_student_id" in names("enrollments")
