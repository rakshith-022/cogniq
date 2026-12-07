"""
COGNIQ - Admin router

  * user management: search/paginate, create, bulk-import, reset password,
    change role, activate/deactivate
  * accessibility accommodations (exempt a student from behavioural scoring)
  * data retention (purge raw telemetry, keep scores)
  * oversight: all exams, an audit trail, and a system/health panel

Every state-changing action here writes an audit entry.
"""
import csv
import io
import os
import platform
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func
from sqlalchemy.orm import Session

import audit
import config
from database import get_db, engine, IS_SQLITE
import models, schemas, auth
from dt_utils import utc_iso
from services import code_runner, semantic_match

router = APIRouter(prefix="/admin", tags=["admin"])
STARTED_AT = time.time()
_email_adapter = TypeAdapter(EmailStr)
MAX_IMPORT_ROWS = 1000


def require_admin(user: models.User = Depends(auth.get_current_user)) -> models.User:
    if user.role != models.Role.admin:
        raise HTTPException(403, "Admin access required")
    return user


def _user_dict(u: models.User) -> dict:
    return {
        "id": u.id, "name": u.name, "email": u.email, "role": u.role.value,
        "is_active": u.is_active,
        "has_accommodation": u.has_accommodation,
        "accommodation_note": u.accommodation_note,
        "time_multiplier": u.time_multiplier,
        "created_at": utc_iso(u.created_at) if u.created_at else None,
    }


def _temp_password() -> str:
    return secrets.token_urlsafe(9)


def _check_password(pw: str) -> None:
    if len(pw) < config.MIN_PASSWORD_LENGTH:
        raise HTTPException(400, f"Password must be at least {config.MIN_PASSWORD_LENGTH} characters.")


# ----------------------------- users -----------------------------
@router.get("/users")
def list_users(q: Optional[str] = None, role: Optional[str] = None,
               page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200),
               db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    query = db.query(models.User)
    if role:
        query = query.filter(models.User.role == role)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(models.User.name.ilike(like) | models.User.email.ilike(like))
    total = query.count()
    users = (query.order_by(models.User.created_at.desc(), models.User.id.desc())
                  .offset((page - 1) * page_size).limit(page_size).all())
    return {"items": [_user_dict(u) for u in users], "total": total,
            "page": page, "page_size": page_size,
            "pages": max(1, -(-total // page_size))}


@router.post("/users")
def create_user(payload: schemas.AdminUserCreate, db: Session = Depends(get_db),
                admin: models.User = Depends(require_admin)):
    if payload.role not in ("student", "teacher", "admin"):
        raise HTTPException(400, "role must be student, teacher, or admin")
    if db.query(models.User).filter(models.User.email == payload.email).first():
        raise HTTPException(400, "Email already registered")
    generated = payload.password is None
    password = payload.password or _temp_password()
    _check_password(password)
    user = models.User(name=payload.name.strip(), email=payload.email,
                       hashed_password=auth.hash_password(password), role=payload.role)
    db.add(user)
    db.commit()
    db.refresh(user)
    audit.record(db, admin, "user.created", "user", user.id, {"email": user.email, "role": payload.role})
    out = _user_dict(user)
    if generated:
        out["temporary_password"] = password   # shown once, never stored in plain text
    return out


@router.post("/users/import")
async def import_users(file: UploadFile = File(...), db: Session = Depends(get_db),
                       admin: models.User = Depends(require_admin)):
    """
    Bulk-create accounts from a CSV with columns: name, email, [role], [password].
    role defaults to student (admin accounts can't be created this way). If no
    password is given a temporary one is generated and returned ONCE so the
    admin can hand it out; it is never stored in readable form.
    """
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(400, "Only .csv files are supported.")
    try:
        text = (await file.read()).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "Could not read file as UTF-8. Re-save as CSV UTF-8.")

    reader = csv.DictReader(io.StringIO(text))
    cols = [c.strip().lower() for c in (reader.fieldnames or [])]
    if "name" not in cols or "email" not in cols:
        raise HTTPException(400, "CSV needs at least 'name' and 'email' columns.")

    rows, skipped, seen = [], [], set()
    for n, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if len(rows) + len(skipped) >= MAX_IMPORT_ROWS:
            raise HTTPException(400, f"Too many rows (limit {MAX_IMPORT_ROWS} per import).")
        try:
            email = str(_email_adapter.validate_python(row.get("email", ""))).lower()
        except ValidationError:
            skipped.append({"row": n, "email": row.get("email", ""), "reason": "invalid email"})
            continue
        role = (row.get("role") or "student").lower()
        if role not in ("student", "teacher"):
            skipped.append({"row": n, "email": email, "reason": "role must be student or teacher"})
            continue
        if not row.get("name"):
            skipped.append({"row": n, "email": email, "reason": "name is required"})
            continue
        if email in seen:
            skipped.append({"row": n, "email": email, "reason": "duplicate within file"})
            continue
        pw = row.get("password") or ""
        if pw and len(pw) < config.MIN_PASSWORD_LENGTH:
            skipped.append({"row": n, "email": email, "reason": f"password shorter than {config.MIN_PASSWORD_LENGTH}"})
            continue
        seen.add(email)
        rows.append({"name": row["name"], "email": email, "role": role,
                     "password": pw or _temp_password(), "generated": not pw})

    existing = {e for (e,) in db.query(models.User.email).filter(
        models.User.email.in_([r["email"] for r in rows])).all()} if rows else set()
    fresh = []
    for r in rows:
        if r["email"] in existing:
            skipped.append({"row": None, "email": r["email"], "reason": "already registered"})
        else:
            fresh.append(r)

    # bcrypt is deliberately slow (~0.2s each) but releases the GIL, so hashing
    # in a small pool makes a class-sized import several times faster.
    with ThreadPoolExecutor(max_workers=4) as pool:
        hashes = list(pool.map(auth.hash_password, [r["password"] for r in fresh]))
    db.bulk_save_objects([
        models.User(name=r["name"], email=r["email"], hashed_password=h, role=r["role"])
        for r, h in zip(fresh, hashes)
    ])
    db.commit()
    audit.record(db, admin, "user.bulk_imported", "user", "", {"created": len(fresh), "skipped": len(skipped)})
    return {
        "created": [{"name": r["name"], "email": r["email"], "role": r["role"],
                     "temporary_password": r["password"] if r["generated"] else None} for r in fresh],
        "skipped": skipped,
    }


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: int, payload: schemas.AdminPasswordReset,
                   db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(404, "User not found")
    generated = payload.new_password is None
    password = payload.new_password or _temp_password()
    _check_password(password)
    user.hashed_password = auth.hash_password(password)
    db.commit()
    audit.record(db, admin, "user.password_reset", "user", user.id, {"email": user.email})
    return {"ok": True, "temporary_password": password if generated else None}


@router.post("/users/{user_id}/role")
def change_role(user_id: int, payload: schemas.AdminRoleChange,
                db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    if payload.role not in ("student", "teacher", "admin"):
        raise HTTPException(400, "role must be student, teacher, or admin")
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(400, "You cannot change your own role")
    old = user.role.value
    user.role = payload.role
    db.commit()
    audit.record(db, admin, "user.role_changed", "user", user.id, {"from": old, "to": payload.role})
    return {"ok": True, "role": payload.role}


@router.post("/users/{user_id}/accommodation")
def set_accommodation(user_id: int, payload: schemas.AccommodationIn,
                      db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    """
    Grant or revoke an accessibility accommodation. A student with one is
    exempted from AI-dependency scoring: assistive input (dictation, screen
    readers, switch access) produces low-keystroke, paste-heavy telemetry that
    looks exactly like what the scorer flags, so scoring it would systematically
    penalise disabled students.
    """
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(404, "User not found")
    if payload.has_accommodation and not (payload.note or "").strip():
        raise HTTPException(400, "A note is required when granting an accommodation")
    if payload.time_multiplier < 1.0 or payload.time_multiplier > 3.0:
        raise HTTPException(400, "Time multiplier must be between 1.0 and 3.0")

    user.has_accommodation = payload.has_accommodation
    user.accommodation_note = payload.note or ""
    user.time_multiplier = payload.time_multiplier
    db.commit()
    audit.record(db, admin, "accommodation.updated", "user", user.id,
                 {"granted": payload.has_accommodation, "time_multiplier": payload.time_multiplier,
                  "note": payload.note or ""})
    return {"ok": True, "user_id": user.id, "has_accommodation": user.has_accommodation}


@router.post("/users/{user_id}/active")
def set_active(user_id: int, active: bool, db: Session = Depends(get_db),
               admin: models.User = Depends(require_admin)):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(400, "You cannot deactivate your own account")
    user.is_active = active
    db.commit()
    audit.record(db, admin, "user.activated" if active else "user.deactivated", "user", user.id,
                 {"email": user.email})
    return {"ok": True, "is_active": user.is_active}


# --------------------------- data retention ---------------------------
@router.get("/retention/preview")
def retention_preview(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    now = datetime.utcnow()
    due = []
    for exam in db.query(models.Exam).all():
        cutoff = exam.end_time + timedelta(days=exam.telemetry_retention_days or 30)
        if now < cutoff:
            continue
        subs = db.query(models.Submission).filter(
            models.Submission.exam_id == exam.id,
            models.Submission.telemetry_purged == False,  # noqa: E712
        ).all()
        if not subs:
            continue
        count = db.query(models.TelemetryEvent).filter(
            models.TelemetryEvent.submission_id.in_([s.id for s in subs])).count()
        due.append({"exam_id": exam.id, "exam_title": exam.title, "ended": utc_iso(exam.end_time),
                    "retention_days": exam.telemetry_retention_days,
                    "submissions": len(subs), "events_to_delete": count})
    return {"as_of": utc_iso(now), "exams_due": due,
            "total_events": sum(d["events_to_delete"] for d in due)}


@router.post("/retention/purge")
def retention_purge(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    """
    Deletes raw telemetry for exams past their retention window. The computed
    dependency score and per-signal breakdown are KEPT - they are the audit
    record of a decision that may need defending later.
    """
    now = datetime.utcnow()
    purged_events = purged_subs = 0
    for exam in db.query(models.Exam).all():
        cutoff = exam.end_time + timedelta(days=exam.telemetry_retention_days or 30)
        if now < cutoff:
            continue
        subs = db.query(models.Submission).filter(
            models.Submission.exam_id == exam.id,
            models.Submission.telemetry_purged == False,  # noqa: E712
        ).all()
        for sub in subs:
            purged_events += db.query(models.TelemetryEvent).filter(
                models.TelemetryEvent.submission_id == sub.id).delete(synchronize_session=False)
            sub.telemetry_purged = True
            purged_subs += 1
    db.commit()
    audit.record(db, admin, "retention.purged", "telemetry", "",
                 {"events_deleted": purged_events, "submissions": purged_subs})
    return {"ok": True, "submissions_purged": purged_subs, "events_deleted": purged_events}


# ------------------------------ oversight ------------------------------
@router.get("/stats")
def platform_stats(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    subs = db.query(models.Submission).filter(
        models.Submission.status.in_(["submitted", "reviewed"])).all()
    deps = [s.dependency_score for s in subs if s.dependency_score is not None]
    bands = {"low": 0, "borderline": 0, "high": 0}
    for s in subs:
        if s.dependency_band:
            bands[s.dependency_band] = bands.get(s.dependency_band, 0) + 1

    verdicts = db.query(models.ReviewVerdict).all()
    vcount = {"genuine": 0, "ai_assisted": 0, "inconclusive": 0}
    for v in verdicts:
        vcount[v.decision] = vcount.get(v.decision, 0) + 1

    # How often did a human disagree with a flag? The single most useful number
    # for judging whether the thresholds are set sensibly.
    flagged_cleared = sum(
        1 for v in verdicts
        if v.decision == "genuine" and v.submission
        and v.submission.dependency_band in ("borderline", "high"))

    return {
        "users": {
            "total": db.query(models.User).count(),
            "students": db.query(models.User).filter(models.User.role == models.Role.student).count(),
            "teachers": db.query(models.User).filter(models.User.role == models.Role.teacher).count(),
            "accommodated": db.query(models.User).filter(models.User.has_accommodation == True).count(),  # noqa: E712
        },
        "exams": db.query(models.Exam).count(),
        "submissions": len(subs),
        "average_dependency": round(sum(deps) / len(deps), 1) if deps else 0,
        "bands": bands,
        "verdicts": vcount,
        "flagged_but_cleared_by_teacher": flagged_cleared,
        "telemetry_events_stored": db.query(models.TelemetryEvent).count(),
        "live_exams": db.query(models.Exam).filter(
            models.Exam.start_time <= datetime.utcnow(),
            models.Exam.end_time >= datetime.utcnow(),
        ).count(),
        "exams_this_week": db.query(models.Exam).filter(
            models.Exam.start_time >= datetime.utcnow() - timedelta(days=7)
        ).count(),
        "submissions_today": db.query(models.Submission).filter(
            models.Submission.submitted_at >= datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        ).count(),
    }


@router.get("/exams")
def all_exams(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200),
              db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    total = db.query(models.Exam).count()
    exams = (db.query(models.Exam).order_by(models.Exam.id.desc())
               .offset((page - 1) * page_size).limit(page_size).all())
    ids = [e.id for e in exams]
    counts = {}
    if ids:
        for exam_id, status, n in db.query(models.Submission.exam_id, models.Submission.status,
                                           func.count()).filter(
                models.Submission.exam_id.in_(ids)).group_by(
                models.Submission.exam_id, models.Submission.status).all():
            counts.setdefault(exam_id, {})[status] = n
    teachers = {u.id: u.name for u in db.query(models.User).filter(
        models.User.id.in_({e.teacher_id for e in exams})).all()} if exams else {}
    now = datetime.utcnow()
    items = []
    for e in exams:
        c = counts.get(e.id, {})
        state = "upcoming" if now < e.start_time else ("closed" if now > e.end_time else "open")
        items.append({
            "id": e.id, "title": e.title, "teacher": teachers.get(e.teacher_id, "?"),
            "course": e.course.name if e.course else None, "state": state,
            "start_time": utc_iso(e.start_time), "end_time": utc_iso(e.end_time),
            "results_released": e.results_released, "is_practice": e.is_practice,
            "in_progress": c.get("in_progress", 0),
            "submitted": c.get("submitted", 0) + c.get("reviewed", 0),
        })
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "pages": max(1, -(-total // page_size))}


@router.get("/audit")
def audit_log(action: Optional[str] = None, q: Optional[str] = None,
              page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
              db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    import json
    query = db.query(models.AuditLog)
    if action:
        query = query.filter(models.AuditLog.action.like(f"{action}%"))
    if q:
        query = query.filter(models.AuditLog.actor_email.ilike(f"%{q.strip()}%"))
    total = query.count()
    rows = (query.order_by(models.AuditLog.id.desc())
                 .offset((page - 1) * page_size).limit(page_size).all())
    return {
        "items": [{
            "id": r.id, "created_at": utc_iso(r.created_at), "actor": r.actor_email or "(anonymous)",
            "actor_role": r.actor_role, "action": r.action, "target_type": r.target_type,
            "target_id": r.target_id, "detail": json.loads(r.detail_json or "{}"),
            "ip": r.ip_address,
        } for r in rows],
        "total": total, "page": page, "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
    }


@router.get("/system")
def system_info(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    return {
        "version": config.APP_VERSION,
        "environment": config.ENV,
        "python": platform.python_version(),
        "uptime_seconds": int(time.time() - STARTED_AT),
        "database": {
            "dialect": engine.dialect.name,
            "connection_pool": None if IS_SQLITE else {
                "size": config.DB_POOL_SIZE, "max_overflow": config.DB_MAX_OVERFLOW},
            "note": ("SQLite (WAL mode) - fine for a department-scale deployment; "
                     "use PostgreSQL via DATABASE_URL for heavier concurrent load.") if IS_SQLITE else "",
        },
        "code_execution": {
            "max_concurrent_runs": config.CODE_EXEC_MAX_CONCURRENCY,
            "languages": code_runner.all_languages_with_status(),
        },
        "semantic_grading_backend": semantic_match.BACKEND,
        "security": {
            "min_password_length": config.MIN_PASSWORD_LENGTH,
            "login_max_attempts": config.LOGIN_MAX_ATTEMPTS,
            "lockout_seconds": config.LOGIN_LOCKOUT_SECONDS,
            "teacher_self_registration": config.ALLOW_TEACHER_SELF_REGISTRATION,
            "secret_key_is_default": config.SECRET_KEY.startswith("cogniq-development-only"),
        },
        "counts": {
            "users": db.query(models.User).count(),
            "exams": db.query(models.Exam).count(),
            "submissions": db.query(models.Submission).count(),
            "in_progress": db.query(models.Submission).filter(
                models.Submission.status == "in_progress").count(),
            "telemetry_events": db.query(models.TelemetryEvent).count(),
            "audit_entries": db.query(models.AuditLog).count(),
        },
    }
