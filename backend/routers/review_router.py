import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session
from typing import List, Optional

from database import get_db
import audit
import models, schemas, auth
from services import peer_similarity
from dt_utils import utc_iso

router = APIRouter(prefix="/review", tags=["review"])


@router.get("/queue/{exam_id}", response_model=List[schemas.SubmissionSummaryOut])
def review_queue(exam_id: int, band: Optional[str] = None, db: Session = Depends(get_db),
                  teacher: models.User = Depends(auth.require_teacher)):
    """
    Lists submitted attempts for an exam, sorted highest-dependency-score
    first so the riskiest cases surface at the top of the teacher's queue.
    Optional ?band=borderline|high|low filter.
    """
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id, models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    q = db.query(models.Submission).filter(
        models.Submission.exam_id == exam_id,
        models.Submission.status == "submitted",
    )
    if band:
        q = q.filter(models.Submission.dependency_band == band)

    subs = q.all()
    subs.sort(key=lambda s: (s.dependency_score or 0), reverse=True)

    out = []
    for s in subs:
        student = db.query(models.User).filter(models.User.id == s.student_id).first()
        out.append({
            "id": s.id,
            "student_name": student.name if student else "Unknown",
            "student_email": student.email if student else "",
            "status": s.status,
            "total_score": s.total_score,
            "max_score": s.max_score,
            "dependency_score": s.dependency_score,
            "dependency_band": s.dependency_band,
            "submitted_at": s.submitted_at,
        })
    return out


@router.post("/{submission_id}/verdict")
def submit_verdict(submission_id: int, payload: schemas.ReviewVerdictIn, db: Session = Depends(get_db),
                    teacher: models.User = Depends(auth.require_teacher)):
    submission = db.query(models.Submission).filter(models.Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(404, "Submission not found")
    if submission.exam.teacher_id != teacher.id:
        raise HTTPException(403, "Not your exam")
    if payload.decision not in ("genuine", "ai_assisted", "inconclusive"):
        raise HTTPException(400, "decision must be genuine | ai_assisted | inconclusive")
    if not payload.comment or not payload.comment.strip():
        # Mandatory justification - accountability / audit trail (see project ethics section)
        raise HTTPException(400, "A justification comment is required for every verdict")

    existing = submission.verdict
    if existing:
        existing.decision = payload.decision
        existing.comment = payload.comment
        existing.penalty_applied = payload.penalty_applied
        existing.reviewer_id = teacher.id
    else:
        db.add(models.ReviewVerdict(
            submission_id=submission.id,
            reviewer_id=teacher.id,
            decision=payload.decision,
            comment=payload.comment,
            penalty_applied=payload.penalty_applied,
        ))
    submission.status = "reviewed"
    db.commit()
    audit.record(db, teacher, "verdict.saved", "submission", submission.id,
                 {"decision": payload.decision, "penalty": payload.penalty_applied, "comment": payload.comment})
    return {"ok": True}


@router.get("/collusion/{exam_id}")
def collusion_report(exam_id: int, db: Session = Depends(get_db),
                      teacher: models.User = Depends(auth.require_teacher)):
    """
    Cross-student similarity report for one exam.

    This catches a category the dependency score structurally cannot: two
    students who shared answers with each other both produce completely normal
    typing behaviour and would both score LOW on AI-dependency. Comparing
    submissions against each other is the only way to see it.
    """
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    submissions = db.query(models.Submission).filter(
        models.Submission.exam_id == exam_id,
        models.Submission.status.in_(["submitted", "reviewed"]),
    ).all()

    if len(submissions) < 2:
        return {"pairs": [], "note": "At least two submitted attempts are needed to compare."}

    student_names = {
        u.id: u.name for u in db.query(models.User).filter(
            models.User.id.in_([s.student_id for s in submissions])
        ).all()
    }

    questions_payload = []
    for question in exam.questions:
        if question.type == models.QuestionType.mcq:
            continue  # MCQs collide by design - comparing them is meaningless
        entries = []
        for sub in submissions:
            attempt = db.query(models.AnswerAttempt).filter(
                models.AnswerAttempt.submission_id == sub.id,
                models.AnswerAttempt.question_id == question.id,
            ).first()
            if attempt and (attempt.answer_text or "").strip():
                entries.append({
                    "submission_id": sub.id,
                    "student_name": student_names.get(sub.student_id, "Unknown"),
                    "answer_text": attempt.answer_text,
                })
        if len(entries) >= 2:
            questions_payload.append({
                "question_id": question.id,
                "type": question.type.value,
                "prompt": question.prompt,
                "entries": entries,
            })

    report = peer_similarity.analyse_exam(questions_payload)

    # Persist each submission's worst pairing so it shows in the gradebook.
    for sub in submissions:
        sub.peer_similarity_score = report["by_student"].get(sub.id)
    db.commit()

    prompts = {q["question_id"]: q["prompt"] for q in questions_payload}
    for p in report["pairs"]:
        p["prompt"] = prompts.get(p["question_id"], "")

    return {
        "exam_id": exam_id,
        "compared_submissions": len(submissions),
        "flagged_pairs": len(report["pairs"]),
        "threshold": peer_similarity.FLAG_THRESHOLD,
        "pairs": report["pairs"][:50],
        "note": "High similarity on short or highly constrained answers is expected "
                "and often meaningless. Read the matched answers side by side before "
                "drawing any conclusion.",
    }


@router.post("/regrade/{submission_id}/{question_id}")
def regrade_answer(submission_id: int, question_id: int,
                    payload: schemas.RegradeIn, db: Session = Depends(get_db),
                    teacher: models.User = Depends(auth.require_teacher)):
    """
    Teacher override of an auto-assigned mark.

    Needed because semantic matching is a heuristic: it will sometimes
    under-credit a correct answer phrased unusually, or over-credit one that
    uses the right vocabulary without understanding. The auto value is kept
    alongside the override so the two are always comparable - which also gives
    you real data on how often the grader disagrees with a human.
    """
    submission = db.query(models.Submission).filter(models.Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(404, "Submission not found")
    if submission.exam.teacher_id != teacher.id:
        raise HTTPException(403, "Not your exam")

    attempt = db.query(models.AnswerAttempt).filter(
        models.AnswerAttempt.submission_id == submission_id,
        models.AnswerAttempt.question_id == question_id,
    ).first()
    if not attempt:
        raise HTTPException(404, "Answer not found")

    question = db.query(models.Question).filter(models.Question.id == question_id).first()
    if payload.marks < 0 or payload.marks > question.marks:
        raise HTTPException(400, f"Marks must be between 0 and {question.marks}")

    if attempt.auto_awarded_marks is None:
        attempt.auto_awarded_marks = attempt.awarded_marks

    attempt.awarded_marks = payload.marks
    attempt.manual_override = True
    attempt.manual_comment = payload.comment or ""

    # Recompute the submission total from all its answers.
    all_attempts = db.query(models.AnswerAttempt).filter(
        models.AnswerAttempt.submission_id == submission_id
    ).all()
    submission.total_score = round(sum(a.awarded_marks or 0 for a in all_attempts), 2)
    db.commit()
    audit.record(db, teacher, "grade.overridden", "submission", submission_id,
                 {"question_id": question_id, "auto": attempt.auto_awarded_marks, "new": attempt.awarded_marks,
                  "comment": payload.comment})

    return {"ok": True, "new_total": submission.total_score,
            "auto_was": attempt.auto_awarded_marks, "now": attempt.awarded_marks}


@router.get("/export/{exam_id}.csv")
def export_csv(exam_id: int, db: Session = Depends(get_db),
                teacher: models.User = Depends(auth.require_teacher)):
    """Downloadable gradebook: marks, dependency scores, verdicts, one row per student."""
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    subs = db.query(models.Submission).filter(models.Submission.exam_id == exam_id).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Student", "Email", "Status", "Marks", "Max", "Percentage",
        "Dependency Score", "Band", "Peer Similarity", "Scoring Exempt",
        "Teacher Verdict", "Verdict Comment", "Submitted At",
    ])
    for s in subs:
        student = db.query(models.User).filter(models.User.id == s.student_id).first()
        pct = round(100 * s.total_score / s.max_score, 1) if s.max_score else 0
        writer.writerow([
            student.name if student else "", student.email if student else "",
            s.status, s.total_score, s.max_score, pct,
            s.dependency_score if s.dependency_score is not None else "",
            s.dependency_band or "",
            s.peer_similarity_score if s.peer_similarity_score is not None else "",
            "yes" if s.scoring_exempt else "no",
            s.verdict.decision if s.verdict else "",
            s.verdict.comment if s.verdict else "",
            utc_iso(s.submitted_at) if s.submitted_at else "",
        ])

    safe_title = "".join(c if c.isalnum() else "_" for c in exam.title)[:40]
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="cogniq_{safe_title}.csv"'},
    )
