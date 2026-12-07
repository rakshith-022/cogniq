import json
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from database import get_db
import audit
import models, schemas, auth

router = APIRouter(prefix="/exams", tags=["exams"])


def _exam_out(exam: models.Exam, db: Session = None) -> dict:
    """
    Built explicitly rather than handed to Pydantic as a raw ORM object -
    course_name doesn't exist as a column on Exam, only as a relationship, and
    from_attributes mode silently defaults missing attributes instead of
    erroring (the exact bug the question bank hit earlier in this project).
    """
    out = {
        "id": exam.id,
        "title": exam.title,
        "description": exam.description,
        "course_id": exam.course_id,
        "course_name": exam.course.name if exam.course else None,
        "duration_minutes": exam.duration_minutes,
        "start_time": exam.start_time,
        "end_time": exam.end_time,
        "results_released": exam.results_released,
        "shuffle_questions": exam.shuffle_questions,
        "is_practice": exam.is_practice,
        "borderline_low": exam.borderline_low,
        "borderline_high": exam.borderline_high,
    }
    if db is not None:
        # Add counts for dashboard display
        out["question_count"] = db.query(models.Question).filter(
            models.Question.exam_id == exam.id
        ).count()
        out["submission_count"] = db.query(models.Submission).filter(
            models.Submission.exam_id == exam.id,
            models.Submission.status != "in_progress",
        ).count()
    return out


@router.post("", response_model=schemas.ExamOut)
def create_exam(payload: schemas.ExamCreate, db: Session = Depends(get_db),
                 teacher: models.User = Depends(auth.require_teacher)):
    if payload.course_id is not None:
        course = db.query(models.Course).filter(
            models.Course.id == payload.course_id, models.Course.teacher_id == teacher.id
        ).first()
        if not course:
            raise HTTPException(404, "Course not found (or not yours)")

    exam = models.Exam(
        title=payload.title,
        description=payload.description,
        teacher_id=teacher.id,
        course_id=payload.course_id,
        duration_minutes=payload.duration_minutes,
        start_time=payload.start_time,
        end_time=payload.end_time,
        borderline_low=payload.borderline_low,
        borderline_high=payload.borderline_high,
        shuffle_questions=payload.shuffle_questions,
        is_practice=payload.is_practice,
        telemetry_retention_days=payload.telemetry_retention_days,
    )
    db.add(exam)
    db.flush()  # get exam.id before commit

    for q in payload.questions:
        question = models.Question(
            exam_id=exam.id,
            type=q.type,
            prompt=q.prompt,
            marks=q.marks,
            order_index=q.order_index,
            options_json=json.dumps(q.options or []),
            correct_option_index=q.correct_option_index,
            starter_code=q.starter_code or "",
            test_cases_json=json.dumps(q.test_cases or []),
            language=q.language or "python",
        )
        db.add(question)
        db.flush()
        for ref in (q.reference_answers or []):
            db.add(models.ReferenceAnswer(question_id=question.id, text=ref))

    db.commit()
    db.refresh(exam)
    audit.record(db, teacher, "exam.created", "exam", exam.id,
                 {"title": exam.title, "questions": len(payload.questions), "course_id": exam.course_id})
    return _exam_out(exam, db)


@router.get("", response_model=List[schemas.ExamOut])
def list_exams(db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user)):
    if user.role == models.Role.teacher:
        exams = db.query(models.Exam).filter(models.Exam.teacher_id == user.id).all()
        return [_exam_out(e, db) for e in exams]

    if user.role == models.Role.admin:
        return [_exam_out(e, db) for e in db.query(models.Exam).all()]

    # Student: visible exams are (a) course-scoped exams for courses they're
    # enrolled in, plus (b) exams with no course at all (kept open/ungated,
    # or created before courses existed) - see the Course model docstring.
    enrolled_course_ids = [
        e.course_id for e in db.query(models.Enrollment).filter(
            models.Enrollment.student_id == user.id
        ).all()
    ]
    exams = db.query(models.Exam).filter(
        (models.Exam.course_id.is_(None)) | (models.Exam.course_id.in_(enrolled_course_ids))
    ).all()
    return [_exam_out(e) for e in exams]


@router.get("/{exam_id}", response_model=schemas.ExamOut)
def get_exam(exam_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    if user.role == models.Role.student and exam.course_id is not None:
        enrolled = db.query(models.Enrollment).filter(
            models.Enrollment.course_id == exam.course_id,
            models.Enrollment.student_id == user.id,
        ).first()
        if not enrolled:
            raise HTTPException(403, "You are not enrolled in this exam's course")

    return _exam_out(exam, db)


@router.post("/{exam_id}/publish")
def publish_results(exam_id: int, released: bool = True, db: Session = Depends(get_db),
                     teacher: models.User = Depends(auth.require_teacher)):
    """
    Toggle whether students can see their own marks/dependency data for this
    exam. Held back by default (results_released starts False) so a teacher
    can review flagged submissions before anyone sees a score - releasing
    early and then discovering a case that needed a penalty applied is a
    worse experience than a short delay.
    """
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")
    exam.results_released = released
    db.commit()
    audit.record(db, teacher, "results.published" if released else "results.unpublished",
                 "exam", exam.id, {"title": exam.title})
    return {"ok": True, "results_released": exam.results_released}


@router.post("/{exam_id}/clone")
def clone_exam(exam_id: int, db: Session = Depends(get_db),
               teacher: models.User = Depends(auth.require_teacher)):
    """
    Duplicate an exam (title, description, questions, settings) so a teacher
    can reuse a past paper without re-entering every question. The clone starts
    with no submissions and results_released=False, shifted one week forward.
    """
    import datetime
    source = db.query(models.Exam).filter(
        models.Exam.id == exam_id, models.Exam.teacher_id == teacher.id
    ).first()
    if not source:
        raise HTTPException(404, "Exam not found")

    new_exam = models.Exam(
        title=f"Copy of {source.title}",
        description=source.description,
        teacher_id=teacher.id,
        course_id=source.course_id,
        duration_minutes=source.duration_minutes,
        start_time=source.start_time + datetime.timedelta(days=7),
        end_time=source.end_time + datetime.timedelta(days=7),
        borderline_low=source.borderline_low,
        borderline_high=source.borderline_high,
        shuffle_questions=source.shuffle_questions,
        is_practice=source.is_practice,
        telemetry_retention_days=source.telemetry_retention_days,
        results_released=False,
    )
    db.add(new_exam)
    db.flush()

    for q in db.query(models.Question).filter(models.Question.exam_id == source.id).all():
        new_q = models.Question(
            exam_id=new_exam.id,
            type=q.type,
            prompt=q.prompt,
            marks=q.marks,
            order_index=q.order_index,
            options_json=q.options_json,
            correct_option_index=q.correct_option_index,
            starter_code=q.starter_code,
            test_cases_json=q.test_cases_json,
            language=q.language,
        )
        db.add(new_q)
        db.flush()
        for ref in db.query(models.ReferenceAnswer).filter(models.ReferenceAnswer.question_id == q.id).all():
            db.add(models.ReferenceAnswer(question_id=new_q.id, text=ref.text))

    db.commit()
    db.refresh(new_exam)
    audit.record(db, teacher, "exam.cloned", "exam", new_exam.id,
                 {"source_id": source.id, "source_title": source.title})
    return _exam_out(new_exam, db)


@router.patch("/{exam_id}")
def update_exam(exam_id: int, payload: dict, db: Session = Depends(get_db),
                 teacher: models.User = Depends(auth.require_teacher)):
    """Partial update — currently supports: title, description, start_time, end_time, duration_minutes,
    borderline_low, borderline_high, shuffle_questions, is_practice, results_released."""
    exam = db.query(models.Exam).filter(
        models.Exam.id == exam_id, models.Exam.teacher_id == teacher.id
    ).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    allowed = {"title", "description", "start_time", "end_time", "duration_minutes",
               "borderline_low", "borderline_high", "shuffle_questions", "is_practice", "results_released"}
    for key, val in payload.items():
        if key not in allowed:
            continue
        if key in ("start_time", "end_time") and isinstance(val, str):
            from datetime import datetime as _dt
            val = _dt.fromisoformat(val.replace("Z", "+00:00")).replace(tzinfo=None)
        setattr(exam, key, val)
    db.commit()
    db.refresh(exam)
    audit.record(db, teacher, "exam.updated", "exam", exam_id,
                 {"fields": list(payload.keys())})
    return _exam_out(exam, db)


@router.delete("/{exam_id}")
def delete_exam(exam_id: int, db: Session = Depends(get_db),
                 teacher: models.User = Depends(auth.require_teacher)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")
    title = exam.title
    db.delete(exam)
    db.commit()
    audit.record(db, teacher, "exam.deleted", "exam", exam_id, {"title": title})
    return {"ok": True}


# ── Question CRUD for existing exams ─────────────────────────────────────────

def _q_out(q: models.Question) -> dict:
    refs = [r.text for r in q.reference_answers] if hasattr(q, "reference_answers") else []
    return {
        "id": q.id, "type": q.type.value, "prompt": q.prompt, "marks": q.marks,
        "order_index": q.order_index,
        "options": json.loads(q.options_json or "[]"),
        "correct_option_index": q.correct_option_index,
        "starter_code": q.starter_code or "",
        "language": q.language or "python",
        "test_cases": json.loads(q.test_cases_json or "[]"),
        "reference_answers": refs,
    }


@router.get("/{exam_id}/questions")
def list_questions(exam_id: int, db: Session = Depends(get_db),
                   teacher: models.User = Depends(auth.require_teacher)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")
    qs = sorted(exam.questions, key=lambda q: q.order_index)
    return {"exam_id": exam_id, "questions": [_q_out(q) for q in qs]}


@router.post("/{exam_id}/questions")
def add_question(exam_id: int, payload: schemas.QuestionIn,
                 db: Session = Depends(get_db),
                 teacher: models.User = Depends(auth.require_teacher)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")
    max_idx = max((q.order_index for q in exam.questions), default=-1) + 1
    q = models.Question(
        exam_id=exam_id,
        type=payload.type,
        prompt=payload.prompt,
        marks=payload.marks,
        order_index=payload.order_index if payload.order_index else max_idx,
        options_json=json.dumps(payload.options or []),
        correct_option_index=payload.correct_option_index,
        starter_code=payload.starter_code or "",
        test_cases_json=json.dumps(payload.test_cases or []),
        language=payload.language or "python",
    )
    db.add(q)
    db.flush()
    for ref in (payload.reference_answers or []):
        db.add(models.ReferenceAnswer(question_id=q.id, text=ref))
    db.commit()
    db.refresh(q)
    audit.record(db, teacher, "question.added", "question", q.id, {"exam_id": exam_id})
    return _q_out(q)


@router.patch("/{exam_id}/questions/{question_id}")
def update_question(exam_id: int, question_id: int, payload: dict,
                    db: Session = Depends(get_db),
                    teacher: models.User = Depends(auth.require_teacher)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")
    q = db.query(models.Question).filter(models.Question.id == question_id,
                                          models.Question.exam_id == exam_id).first()
    if not q:
        raise HTTPException(404, "Question not found")
    if "prompt" in payload:     q.prompt = payload["prompt"]
    if "marks" in payload:      q.marks = payload["marks"]
    if "options" in payload:    q.options_json = json.dumps(payload["options"])
    if "correct_option_index" in payload: q.correct_option_index = payload["correct_option_index"]
    if "starter_code" in payload: q.starter_code = payload["starter_code"]
    if "language" in payload:   q.language = payload["language"]
    if "test_cases" in payload: q.test_cases_json = json.dumps(payload["test_cases"])
    if "reference_answers" in payload:
        db.query(models.ReferenceAnswer).filter(models.ReferenceAnswer.question_id == q.id).delete()
        for ref in payload["reference_answers"]:
            db.add(models.ReferenceAnswer(question_id=q.id, text=ref))
    db.commit()
    db.refresh(q)
    return _q_out(q)


@router.delete("/{exam_id}/questions/{question_id}")
def delete_question(exam_id: int, question_id: int,
                    db: Session = Depends(get_db),
                    teacher: models.User = Depends(auth.require_teacher)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")
    q = db.query(models.Question).filter(models.Question.id == question_id,
                                          models.Question.exam_id == exam_id).first()
    if not q:
        raise HTTPException(404, "Question not found")
    db.delete(q)
    db.commit()
    audit.record(db, teacher, "question.deleted", "question", question_id, {"exam_id": exam_id})
    return {"ok": True}
