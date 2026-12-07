"""
COGNIQ - Live invigilation

A teacher's real-time view of an exam in progress: who is online, which
question they're on, how long they have left, and running counts of
integrity-relevant events.

DESIGN CHOICE (worth defending in a viva): this is POLL-based, not an
in-memory WebSocket broadcast. The student page writes a cheap heartbeat to the
database; the teacher page polls this endpoint every few seconds. Because all
state is in the database, it keeps working unchanged when the app runs as
several worker processes behind a load balancer - an in-memory WebSocket hub
would silently show each teacher only the students connected to the same
process. WebSockets/SSE are the natural upgrade once a shared message broker
(e.g. Redis pub/sub) is in place; the response shape here would stay the same.
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

import config
from database import get_db
import models, auth
from dt_utils import utc_iso
from routers.submissions_router import _deadline_for

router = APIRouter(prefix="/live", tags=["live-monitor"])

FLAG_GROUPS = {
    "focus":        ("focus_loss", "tab_hidden"),
    "paste":        ("paste", "proctor_preexisting_paste"),
    "camera":       ("proctor_face_absent", "proctor_multiple_faces", "proctor_camera_denied"),
    "fullscreen":   ("fullscreen_exit",),
    "context_menu": ("context_menu",),
    "large_paste":  ("large_paste",),
    "devtools":     ("devtools_open_heuristic",),
}
_TYPE_TO_GROUP = {t: g for g, types in FLAG_GROUPS.items() for t in types}
ATTENTION_THRESHOLD = 3     # total flags at which a row is highlighted


def _presence(last_seen: Optional[datetime], started_at: datetime, now: datetime):
    reference = last_seen or started_at
    seconds = max(0, int((now - reference).total_seconds()))
    if seconds <= config.LIVE_ONLINE_SECONDS:
        return "online", seconds
    if seconds <= config.LIVE_IDLE_SECONDS:
        return "idle", seconds
    return "offline", seconds


@router.get("/{exam_id}")
def live_view(exam_id: int, db: Session = Depends(get_db),
              teacher: models.User = Depends(auth.require_teacher)):
    exam = db.query(models.Exam).filter(models.Exam.id == exam_id,
                                         models.Exam.teacher_id == teacher.id).first()
    if not exam:
        raise HTTPException(404, "Exam not found")

    now = datetime.utcnow()
    subs = db.query(models.Submission).filter(models.Submission.exam_id == exam_id).all()
    sub_ids = [s.id for s in subs]
    students = {u.id: u for u in db.query(models.User).filter(
        models.User.id.in_({s.student_id for s in subs})).all()} if subs else {}

    # All flag counts for every student in ONE grouped query (not one per student).
    flag_counts = {}
    if sub_ids:
        rows = db.query(models.TelemetryEvent.submission_id, models.TelemetryEvent.event_type,
                        func.count()).filter(
            models.TelemetryEvent.submission_id.in_(sub_ids),
            models.TelemetryEvent.event_type.in_(list(_TYPE_TO_GROUP)),
        ).group_by(models.TelemetryEvent.submission_id, models.TelemetryEvent.event_type).all()
        for sid, etype, n in rows:
            flag_counts.setdefault(sid, {g: 0 for g in FLAG_GROUPS})[_TYPE_TO_GROUP[etype]] += n

    ordered_questions = sorted(exam.questions, key=lambda q: q.order_index)
    q_number = {q.id: i + 1 for i, q in enumerate(ordered_questions)}

    rows_out = []
    for s in subs:
        student = students.get(s.student_id)
        flags = flag_counts.get(s.id, {g: 0 for g in FLAG_GROUPS})
        total_flags = sum(flags.values())
        in_progress = s.status == "in_progress"
        presence, since = _presence(s.last_seen_at, s.started_at, now) if in_progress else (None, None)
        remaining = None
        if in_progress and student:
            remaining = max(0, int((_deadline_for(s, exam, student) - now).total_seconds()))
        rows_out.append({
            "submission_id": s.id,
            "student_name": student.name if student else "Unknown",
            "student_email": student.email if student else "",
            "status": s.status,
            "presence": presence,
            "seconds_since_seen": since,
            "current_question": q_number.get(s.current_question_id),
            "total_questions": len(ordered_questions),
            "seconds_remaining": remaining,
            "flags": flags,
            "flag_total": total_flags,
            "needs_attention": in_progress and total_flags >= ATTENTION_THRESHOLD,
            "started_at": utc_iso(s.started_at) if s.started_at else None,
            "submitted_at": utc_iso(s.submitted_at) if s.submitted_at else None,
        })

    # Active students first, noisiest first; finished students after.
    rows_out.sort(key=lambda r: (r["status"] != "in_progress", -r["flag_total"], r["student_name"]))

    in_progress_rows = [r for r in rows_out if r["status"] == "in_progress"]
    enrolled = None
    if exam.course_id:
        enrolled = db.query(models.Enrollment).filter(models.Enrollment.course_id == exam.course_id).count()

    return {
        "exam": {"id": exam.id, "title": exam.title, "start_time": utc_iso(exam.start_time),
                 "end_time": utc_iso(exam.end_time)},
        "server_time": utc_iso(now),
        "summary": {
            "enrolled": enrolled,
            "started": len(subs),
            "not_started": max(0, enrolled - len(subs)) if enrolled is not None else None,
            "in_progress": len(in_progress_rows),
            "submitted": len(subs) - len(in_progress_rows),
            "online_now": sum(1 for r in in_progress_rows if r["presence"] == "online"),
            "needs_attention": sum(1 for r in rows_out if r["needs_attention"]),
        },
        "rows": rows_out,
    }
