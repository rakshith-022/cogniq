from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database import get_db
import models, auth
from dt_utils import utc_iso

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/exam/{exam_id}")
def exam_analytics(exam_id: int, db: Session = Depends(get_db),
                    teacher: models.User = Depends(auth.require_teacher)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id, models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    subs = db.query(models.Submission).filter(
        models.Submission.exam_id == exam_id,
        models.Submission.status.in_(["submitted", "reviewed"]),
    ).all()

    band_counts = {"low": 0, "borderline": 0, "high": 0}
    scores = []
    dependency_scores = []
    for s in subs:
        if s.dependency_band:
            band_counts[s.dependency_band] = band_counts.get(s.dependency_band, 0) + 1
        if s.dependency_score is not None:
            dependency_scores.append(s.dependency_score)
        if s.max_score:
            scores.append(round(100 * s.total_score / s.max_score, 1))

    avg_score = round(sum(scores) / len(scores), 1) if scores else 0
    avg_dependency = round(sum(dependency_scores) / len(dependency_scores), 1) if dependency_scores else 0

    return {
        "exam_id": exam_id,
        "total_submissions": len(subs),
        "band_counts": band_counts,
        "average_score_pct": avg_score,
        "average_dependency_score": avg_dependency,
        "score_distribution": scores,
        "dependency_distribution": dependency_scores,
    }


@router.get("/student/me")
def my_trend(db: Session = Depends(get_db), student: models.User = Depends(auth.require_student)):
    """Student's own dependency-score trend across all their exams - powers the Self-Insight Dashboard."""
    subs = db.query(models.Submission).filter(
        models.Submission.student_id == student.id,
        models.Submission.status.in_(["submitted", "reviewed"]),
    ).order_by(models.Submission.submitted_at.asc()).all()

    trend = []
    for s in subs:
        exam = s.exam
        if not (exam.is_practice or exam.results_released):
            continue  # not released yet - omit rather than show a placeholder row
        trend.append({
            "exam_id": exam.id,
            "exam_title": exam.title,
            "submitted_at": utc_iso(s.submitted_at) if s.submitted_at else None,
            "score_pct": round(100 * s.total_score / s.max_score, 1) if s.max_score else 0,
            "dependency_score": s.dependency_score,
            "dependency_band": s.dependency_band,
            "peer_similarity_score": s.peer_similarity_score,
            "scoring_exempt": s.scoring_exempt,
        })
    return {"trend": trend}


@router.get("/exam/{exam_id}/roster")
def exam_roster(exam_id: int, db: Session = Depends(get_db),
                 teacher: models.User = Depends(auth.require_teacher)):
    """
    Full class roster for one exam: every student who has a submission, with
    marks, percentage, dependency score/band, and whether a teacher verdict
    has already been recorded.

    This is the teacher's "gradebook" view - the counterpart to the review
    queue. The queue is sorted by risk and exists to triage; this is sorted by
    marks and exists to see the class as a whole.
    """
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    subs = db.query(models.Submission).filter(models.Submission.exam_id == exam_id).all()

    rows = []
    for s in subs:
        student = db.query(models.User).filter(models.User.id == s.student_id).first()
        pct = round(100 * s.total_score / s.max_score, 1) if s.max_score else 0.0
        rows.append({
            "submission_id": s.id,
            "student_id": s.student_id,
            "student_name": student.name if student else "Unknown",
            "student_email": student.email if student else "",
            "status": s.status,
            "total_score": s.total_score,
            "max_score": s.max_score,
            "percentage": pct,
            "dependency_score": s.dependency_score,
            "dependency_band": s.dependency_band,
            "peer_similarity_score": s.peer_similarity_score,
            "scoring_exempt": s.scoring_exempt,
            "submitted_at": utc_iso(s.submitted_at) if s.submitted_at else None,
            "verdict": s.verdict.decision if s.verdict else None,
            "verdict_comment": s.verdict.comment if s.verdict else None,
        })

    rows.sort(key=lambda r: r["percentage"], reverse=True)

    graded = [r for r in rows if r["status"] in ("submitted", "reviewed")]
    pcts = [r["percentage"] for r in graded]
    deps = [r["dependency_score"] for r in graded if r["dependency_score"] is not None]

    return {
        "exam_id": exam_id,
        "exam_title": exam.title,
        "total_students": len(rows),
        "submitted_count": len(graded),
        "in_progress_count": len([r for r in rows if r["status"] == "in_progress"]),
        "reviewed_count": len([r for r in rows if r["verdict"]]),
        "pending_review_count": len([r for r in graded
                                      if r["dependency_band"] in ("borderline", "high") and not r["verdict"]]),
        "class_average_pct": round(sum(pcts) / len(pcts), 1) if pcts else 0.0,
        "highest_pct": max(pcts) if pcts else 0.0,
        "lowest_pct": min(pcts) if pcts else 0.0,
        "class_average_dependency": round(sum(deps) / len(deps), 1) if deps else 0.0,
        "rows": rows,
    }


@router.get("/exam/{exam_id}/question-difficulty")
def question_difficulty(exam_id: int, db: Session = Depends(get_db),
                         teacher: models.User = Depends(auth.require_teacher)):
    """
    Per-question average score, attempt rate, and dependency score.
    Powers the 'question difficulty' panel on the review page.
    """
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    questions = db.query(models.Question).filter(
        models.Question.exam_id == exam_id
    ).order_by(models.Question.order_index).all()

    # Only look at submitted/reviewed submissions for this exam
    sub_ids = {row[0] for row in db.query(models.Submission.id).filter(
        models.Submission.exam_id == exam_id,
        models.Submission.status.in_(["submitted", "reviewed"]),
    ).all()}

    result = []
    for q in questions:
        answers = db.query(models.AnswerAttempt).filter(
            models.AnswerAttempt.question_id == q.id,
            models.AnswerAttempt.submission_id.in_(sub_ids),
        ).all()
        scores = [a.awarded_marks for a in answers if a.awarded_marks is not None]
        avg_score = round(sum(scores) / len(scores), 2) if scores else 0
        avg_pct = round(100 * avg_score / q.marks, 1) if q.marks else 0
        # Paste intensity as a proxy for dependency on this question
        total_paste = sum(a.paste_char_count or 0 for a in answers)
        avg_paste = round(total_paste / len(answers), 1) if answers else 0

        result.append({
            "question_id": q.id,
            "prompt": q.prompt[:60] + ("…" if len(q.prompt) > 60 else ""),
            "type": q.type,
            "max_marks": q.marks,
            "avg_score": avg_score,
            "avg_pct": avg_pct,
            "attempt_count": len(answers),
            "avg_paste_chars": avg_paste,
        })

    return {"exam_id": exam_id, "questions": result}
