import json
import random
from datetime import datetime, timedelta
from collections import defaultdict
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from database import get_db
import models, schemas, auth
from services import semantic_match, dependency_score, code_runner, feedback, peer_similarity
from dt_utils import utc_iso

router = APIRouter(prefix="/submissions", tags=["submissions"])

MAX_TELEMETRY_BATCH = 1000
INTERACTIVE_RUN_WAIT_SECONDS = 20


@router.get("/languages")
def list_languages():
    """Languages whose toolchain is actually installed on this server.
    The exam UI calls this so a student is never offered a language that
    cannot run."""
    return {"languages": code_runner.available_languages()}


@router.get("/languages/status")
def list_languages_status():
    """
    Every language COGNIQ supports, each marked available or not, with what's
    missing. Used on the exam-creation and exam-taking pages to show the full
    picture rather than silently hiding unavailable languages - see the
    docstring on code_runner.all_languages_with_status() for why."""
    return {"languages": code_runner.all_languages_with_status()}


def _deadline_for(submission: models.Submission, exam: models.Exam,
                   student: models.User) -> datetime:
    """
    Effective deadline = whichever comes first: the exam's own end time, or the
    student's personal duration from when they started. Accommodated students
    get their duration multiplied (e.g. 1.25 for 25% extra time).
    """
    multiplier = student.time_multiplier or 1.0
    personal_minutes = exam.duration_minutes * multiplier
    personal_end = submission.started_at + timedelta(minutes=personal_minutes)
    return min(personal_end, exam.end_time)


def _question_out(q: models.Question) -> dict:
    """Student-facing view of a question - strips answer keys."""
    return {
        "id": q.id,
        "type": q.type.value,
        "prompt": q.prompt,
        "marks": q.marks,
        "order_index": q.order_index,
        "options": json.loads(q.options_json or "[]"),
        "starter_code": q.starter_code or "",
        "language": q.language or "python",
    }


@router.post("/start/{exam_id}", response_model=schemas.StartExamResponse)
def start_exam(exam_id: int, db: Session = Depends(get_db),
                student: models.User = Depends(auth.require_student)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    existing = db.query(models.Submission).filter(
        models.Submission.exam_id == exam_id,
        models.Submission.student_id == student.id,
    ).first()
    if existing:
        submission = existing
    else:
        submission = models.Submission(exam_id=exam_id, student_id=student.id)
        db.add(submission)
        db.commit()
        db.refresh(submission)

    # Server-side window check. The client timer is a convenience; it is not
    # the authority, because a student can trivially edit it in devtools.
    now = datetime.utcnow()
    if now > exam.end_time:
        raise HTTPException(403, "This exam has closed.")
    if now < exam.start_time:
        raise HTTPException(403, "This exam has not opened yet.")
    if submission.status in ("submitted", "reviewed"):
        raise HTTPException(403, "You have already submitted this exam.")

    questions = sorted(exam.questions, key=lambda q: q.order_index)
    if exam.shuffle_questions:
        # Seeded on submission id so the order is stable across page reloads -
        # a student refreshing mid-exam must not get a different paper.
        rng = random.Random(submission.id)
        rng.shuffle(questions)

    return {
        "submission_id": submission.id,
        "exam": exam,
        "questions": [_question_out(q) for q in questions],
        "deadline": utc_iso(_deadline_for(submission, exam, student)),
        "is_practice": exam.is_practice,
    }


@router.post("/heartbeat")
def heartbeat(payload: schemas.HeartbeatIn, db: Session = Depends(get_db),
              student: models.User = Depends(auth.require_student)):
    """
    Lightweight 'I'm still here' ping from the exam page (every few seconds).
    One tiny UPDATE - no new rows - so it scales, and because the state lives in
    the database rather than in server memory, the teacher's live monitor sees
    it no matter which server process handled it. Also returns the server's
    idea of the time remaining so the client clock can't drift or be edited.
    """
    submission = db.query(models.Submission).filter(
        models.Submission.id == payload.submission_id,
        models.Submission.student_id == student.id).first()
    if not submission:
        raise HTTPException(404, "Submission not found")
    if submission.status != "in_progress":
        return {"ok": True, "status": submission.status, "seconds_remaining": 0}
    submission.last_seen_at = datetime.utcnow()
    if payload.question_id:
        submission.current_question_id = payload.question_id
    db.commit()
    deadline = _deadline_for(submission, submission.exam, student)
    return {"ok": True, "status": "in_progress",
            "seconds_remaining": max(0, int((deadline - datetime.utcnow()).total_seconds()))}


@router.post("/telemetry")
def post_telemetry(batch: schemas.TelemetryBatch, db: Session = Depends(get_db),
                    student: models.User = Depends(auth.require_student)):
    submission = db.query(models.Submission).filter(models.Submission.id == batch.submission_id).first()
    if not submission or submission.student_id != student.id:
        raise HTTPException(404, "Submission not found")

    if len(batch.events) > MAX_TELEMETRY_BATCH:
        raise HTTPException(413, f"Too many events in one batch (max {MAX_TELEMETRY_BATCH}).")
    # One INSERT statement for the whole batch instead of one ORM object (and
    # one flush round-trip) per event - telemetry is by far the highest-volume
    # write in the system, so this is the path worth making cheap.
    now = datetime.utcnow()
    db.bulk_insert_mappings(models.TelemetryEvent, [
        {"submission_id": submission.id, "question_id": ev.question_id, "event_type": ev.event_type,
         "payload_json": json.dumps(ev.payload or {}), "client_timestamp": ev.client_timestamp or now,
         "server_timestamp": now}
        for ev in batch.events
    ])
    db.commit()
    return {"ok": True, "received": len(batch.events)}


@router.post("/run-code")
def run_code(payload: schemas.CodeRunRequest, db: Session = Depends(get_db),
             student: models.User = Depends(auth.require_student)):
    submission = db.query(models.Submission).filter(models.Submission.id == payload.submission_id).first()
    if not submission or submission.student_id != student.id:
        raise HTTPException(404, "Submission not found")

    question = db.query(models.Question).filter(models.Question.id == payload.question_id).first()
    if not question:
        raise HTTPException(404, "Question not found")

    # Log a run_code telemetry event - used by the dependency scoring engine
    db.add(models.TelemetryEvent(
        submission_id=submission.id,
        question_id=question.id,
        event_type="run_code",
        payload_json=json.dumps({"code_length": len(payload.code)}),
    ))
    db.commit()

    test_cases = json.loads(question.test_cases_json or "[]")
    result = code_runner.run_against_tests(payload.code, payload.language, test_cases,
                                           wait_seconds=INTERACTIVE_RUN_WAIT_SECONDS)
    return result


@router.post("/answer")
def submit_answer(payload: schemas.AnswerSubmit, db: Session = Depends(get_db),
                   student: models.User = Depends(auth.require_student)):
    """Upsert a student's answer for one question (auto-save as they progress)."""
    question = db.query(models.Question).filter(models.Question.id == payload.question_id).first()
    if not question:
        raise HTTPException(404, "Question not found")

    submission = db.query(models.Submission).filter(
        models.Submission.exam_id == question.exam_id,
        models.Submission.student_id == student.id,
    ).first()
    if not submission:
        raise HTTPException(404, "Start the exam before submitting answers")
    if submission.status in ("submitted", "reviewed"):
        raise HTTPException(403, "This submission is already closed.")
    if datetime.utcnow() > _deadline_for(submission, question.exam, student) + timedelta(seconds=30):
        # 30s grace absorbs clock skew and in-flight autosaves.
        raise HTTPException(403, "Your time for this exam has expired.")

    attempt = db.query(models.AnswerAttempt).filter(
        models.AnswerAttempt.submission_id == submission.id,
        models.AnswerAttempt.question_id == question.id,
    ).first()
    if not attempt:
        attempt = models.AnswerAttempt(submission_id=submission.id, question_id=question.id)
        db.add(attempt)

    attempt.answer_text = payload.answer_text or ""
    attempt.selected_option_index = payload.selected_option_index
    if payload.language:
        attempt.chosen_language = payload.language
    db.commit()
    return {"ok": True}


def _aggregate_features(events: List[models.TelemetryEvent], question_id: int,
                         answer_length: int, is_coding: bool) -> dict:
    """
    Turns the raw event stream into the normalized feature dict the scoring
    engine consumes.

    Note the two scopes: question-scoped events (keystrokes, pastes on THIS
    question) vs session-scoped events (camera/fullscreen, which aren't tied
    to a particular question because the student may have been anywhere in
    the paper when they occurred). Session-scoped proctoring anomalies are
    applied to every question's score equally - a deliberate choice, since we
    can't attribute them to one answer without over-claiming precision.
    """
    q_events = [e for e in events if e.question_id == question_id]
    session_events = [e for e in events if e.question_id is None]

    keystroke_count = 0
    paste_chars = 0
    revision_count = 0
    focus_loss = 0
    run_count = 0
    preexisting_paste_count = 0

    for e in q_events:
        payload = json.loads(e.payload_json or "{}")
        if e.event_type == "keystroke":
            keystroke_count += 1
        elif e.event_type == "paste":
            paste_chars += int(payload.get("char_count", 0))
        elif e.event_type == "delete_burst":
            revision_count += 1
        elif e.event_type in ("focus_loss", "tab_hidden"):
            focus_loss += 1
        elif e.event_type == "run_code":
            run_count += 1
        elif e.event_type == "proctor_preexisting_paste":
            preexisting_paste_count += 1

    # Session-scoped signals
    face_absent = 0
    multiple_faces = 0
    fullscreen_exits = 0
    camera_denied = False
    for e in session_events:
        if e.event_type == "proctor_face_absent":
            face_absent += 1
        elif e.event_type == "proctor_multiple_faces":
            multiple_faces += 1
        elif e.event_type == "fullscreen_exit":
            fullscreen_exits += 1
        elif e.event_type == "proctor_camera_denied":
            camera_denied = True
        elif e.event_type in ("focus_loss", "tab_hidden"):
            focus_loss += 1

    if q_events:
        timestamps = sorted(e.client_timestamp for e in q_events)
        time_spent = max(1.0, (timestamps[-1] - timestamps[0]).total_seconds())
    else:
        time_spent = 60.0

    # --- Idle-gap detection ---------------------------------------------
    # Find the longest stretch with no activity on this question, and measure
    # how much content appeared in the events immediately following it. A gap
    # alone means nothing (a student may simply be thinking); a gap followed
    # by a large block of text is the pattern the scorer cares about.
    longest_idle = 0.0
    content_after_idle = 0
    ordered = sorted(q_events, key=lambda e: e.client_timestamp)
    for i in range(1, len(ordered)):
        gap = (ordered[i].client_timestamp - ordered[i - 1].client_timestamp).total_seconds()
        if gap > longest_idle:
            longest_idle = gap
            # Content credited to this gap = keystrokes + pasted chars in the
            # 10 events that followed it.
            chars = 0
            for e in ordered[i:i + 10]:
                if e.event_type == "keystroke":
                    chars += 1
                elif e.event_type == "paste":
                    chars += int(json.loads(e.payload_json or "{}").get("char_count", 0))
            content_after_idle = chars

    return {
        "keystroke_count": keystroke_count,
        "answer_length": max(1, answer_length),
        "paste_char_count": paste_chars,
        "revision_count": revision_count,
        "time_spent_seconds": time_spent,
        "focus_loss_count": focus_loss,
        "run_count": run_count,
        "is_coding": is_coding,
        "preexisting_paste_count": preexisting_paste_count,
        "face_absent_count": face_absent,
        "multiple_faces_count": multiple_faces,
        "fullscreen_exit_count": fullscreen_exits,
        "camera_denied": camera_denied,
        "longest_idle_seconds": longest_idle,
        "content_after_idle_chars": content_after_idle,
    }


@router.post("/finalize", response_model=schemas.SubmissionDetailOut)
def finalize_submission(payload: schemas.SubmitExamRequest, db: Session = Depends(get_db),
                         student: models.User = Depends(auth.require_student)):
    """
    Grades every answer (exact/semantic/test-cases as appropriate), computes
    the per-question and overall AI-dependency score from telemetry, and
    locks the submission.
    """
    submission = db.query(models.Submission).filter(models.Submission.id == payload.submission_id).first()
    if not submission or submission.student_id != student.id:
        raise HTTPException(404, "Submission not found")
    if submission.status == "submitted":
        raise HTTPException(400, "Already submitted")

    exam = submission.exam
    events = db.query(models.TelemetryEvent).filter(
        models.TelemetryEvent.submission_id == submission.id
    ).all()

    events_by_q = defaultdict(list)
    for e in events:
        events_by_q[e.question_id].append(e)

    total_score = 0.0
    max_score = 0.0
    per_question_scores = []
    per_question_detail = []

    for question in exam.questions:
        max_score += question.marks
        attempt = db.query(models.AnswerAttempt).filter(
            models.AnswerAttempt.submission_id == submission.id,
            models.AnswerAttempt.question_id == question.id,
        ).first()
        if not attempt:
            attempt = models.AnswerAttempt(submission_id=submission.id, question_id=question.id)
            db.add(attempt)

        is_coding = question.type == models.QuestionType.coding
        awarded = 0.0

        if question.type == models.QuestionType.mcq:
            correct = attempt.selected_option_index == question.correct_option_index
            attempt.is_correct = correct
            awarded = question.marks if correct else 0.0

        elif question.type == models.QuestionType.subjective:
            refs = [r.text for r in question.reference_answers]
            sim, credit_fraction = semantic_match.grade_subjective(attempt.answer_text, refs)
            attempt.similarity_score = sim
            awarded = round(question.marks * credit_fraction, 2)

        elif question.type == models.QuestionType.coding:
            test_cases = json.loads(question.test_cases_json or "[]")
            lang = attempt.chosen_language or question.language
            result = code_runner.run_against_tests(attempt.answer_text, lang, test_cases)
            total_tc = max(1, result.get("total", 1))
            fraction = result.get("passed", 0) / total_tc
            awarded = round(question.marks * fraction, 2)
            attempt.is_correct = fraction == 1.0

        attempt.awarded_marks = awarded
        attempt.auto_awarded_marks = awarded
        total_score += awarded

        # --- AI-dependency scoring for this question ---
        features = _aggregate_features(
            events_by_q.get(question.id, []) + events_by_q.get(None, []),
            question.id, len(attempt.answer_text or ""), is_coding)
        attempt.keystroke_count = features["keystroke_count"]
        attempt.paste_char_count = features["paste_char_count"]
        attempt.revision_count = features["revision_count"]
        attempt.time_spent_seconds = features["time_spent_seconds"]
        attempt.run_count = features["run_count"]

        result = dependency_score.score_answer(features)
        if student.has_accommodation:
            # Assistive input legitimately produces paste-heavy, low-keystroke
            # telemetry. Scoring it would penalise a disability, so we record
            # the features for transparency but contribute nothing to the score.
            result = {"score": 0.0, "breakdown": {k: 0.0 for k in result["breakdown"]}}
        per_question_scores.append(result["score"])
        per_question_detail.append({
            "question_id": question.id,
            "prompt": question.prompt,
            "awarded_marks": awarded,
            "max_marks": question.marks,
            "dependency_score": result["score"],
            "dependency_breakdown": result["breakdown"],
        })

    overall_score = dependency_score.aggregate_submission_score(per_question_scores)
    band = dependency_score.band_for_score(overall_score, exam.borderline_low, exam.borderline_high)

    submission.total_score = round(total_score, 2)
    submission.max_score = round(max_score, 2)
    submission.dependency_score = overall_score
    submission.dependency_band = band
    submission.dependency_breakdown_json = json.dumps(per_question_detail)
    submission.status = "submitted"
    submission.submitted_at = datetime.utcnow()
    submission.scoring_exempt = bool(student.has_accommodation)

    db.commit()

    visible = exam.is_practice or exam.results_released
    if not visible:
        return {
            "id": submission.id,
            "results_released": False,
            "dependency_score": None,
            "dependency_band": None,
            "dependency_breakdown": {"per_question": [], "feedback": None},
            "total_score": None,
            "max_score": None,
            "per_question": [],
            "verdict": None,
        }

    return {
        "id": submission.id,
        "results_released": True,
        "dependency_score": submission.dependency_score,
        "dependency_band": submission.dependency_band,
        "dependency_breakdown": {
            "per_question": per_question_detail,
            "feedback": feedback.generate_feedback(overall_score, band, per_question_detail),
        },
        "total_score": submission.total_score,
        "max_score": submission.max_score,
        "per_question": per_question_detail,
        "verdict": None,
    }


def _results_visible(exam: models.Exam) -> bool:
    """
    Practice-mode exams show results immediately regardless of the publish
    flag - the entire point of practice mode is instant self-insight with no
    academic weight, so holding those back would defeat its purpose. Every
    other exam respects the teacher's publish decision.
    """
    return exam.is_practice or exam.results_released


@router.get("/mine", response_model=List[schemas.SubmissionSummaryOut])
def my_submissions(db: Session = Depends(get_db), student: models.User = Depends(auth.require_student)):
    subs = db.query(models.Submission).filter(models.Submission.student_id == student.id).all()
    out = []
    for s in subs:
        visible = s.status == "in_progress" or _results_visible(s.exam)
        out.append({
            "id": s.id,
            "exam_id": s.exam_id,
            "exam_title": s.exam.title if s.exam else None,
            "student_name": student.name,
            "student_email": student.email,
            "status": s.status if visible else "pending_release",
            "total_score": s.total_score if visible else None,
            "max_score": s.max_score if visible else None,
            "dependency_score": s.dependency_score if visible else None,
            "dependency_band": s.dependency_band if visible else None,
            "submitted_at": s.submitted_at,
        })
    return out


@router.get("/{submission_id}", response_model=schemas.SubmissionDetailOut)
def get_submission_detail(submission_id: int, db: Session = Depends(get_db),
                           user: models.User = Depends(auth.get_current_user)):
    submission = db.query(models.Submission).filter(models.Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(404, "Submission not found")
    if user.role == models.Role.student and submission.student_id != user.id:
        raise HTTPException(403, "Not your submission")
    if user.role == models.Role.teacher and submission.exam.teacher_id != user.id:
        raise HTTPException(403, "Not your exam")

    detail = json.loads(submission.dependency_breakdown_json or "[]")
    verdict = None
    if submission.verdict:
        verdict = {
            "decision": submission.verdict.decision,
            "comment": submission.verdict.comment,
            "penalty_applied": submission.verdict.penalty_applied,
            "reviewed_at": utc_iso(submission.verdict.reviewed_at),
        }

    # Teachers/admins always see full detail - they're the ones deciding
    # when to release. A student only sees it once released (or immediately
    # for practice-mode exams, or while still in progress since there's
    # nothing to hide yet).
    visible = (
        user.role != models.Role.student
        or submission.status == "in_progress"
        or _results_visible(submission.exam)
    )

    if not visible:
        return {
            "id": submission.id,
            "results_released": False,
            "dependency_score": None,
            "dependency_band": None,
            "dependency_breakdown": {"per_question": [], "feedback": None},
            "total_score": None,
            "max_score": None,
            "per_question": [],
            "verdict": None,
        }

    return {
        "id": submission.id,
        "results_released": True,
        "dependency_score": submission.dependency_score,
        "dependency_band": submission.dependency_band,
        "dependency_breakdown": {
            "per_question": detail,
            "feedback": feedback.generate_feedback(
                submission.dependency_score or 0, submission.dependency_band, detail
            ),
        },
        "total_score": submission.total_score,
        "max_score": submission.max_score,
        "per_question": detail,
        "verdict": verdict,
    }
