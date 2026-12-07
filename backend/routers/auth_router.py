from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

import audit
import config
from database import get_db
from ratelimit import limiter
import models, schemas, auth

router = APIRouter(prefix="/auth", tags=["auth"])


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_password_policy(password: str) -> None:
    if len(password or "") < config.MIN_PASSWORD_LENGTH:
        raise HTTPException(400, f"Password must be at least {config.MIN_PASSWORD_LENGTH} characters.")


@router.post("/register", response_model=schemas.UserOut)
def register(payload: schemas.UserCreate, request: Request, db: Session = Depends(get_db)):
    if payload.role not in ("teacher", "student"):
        # Admin accounts are provisioned by seed.py / an existing admin, never
        # self-registered - otherwise anyone could grant themselves the ability
        # to exempt students from scoring.
        raise HTTPException(400, "role must be 'teacher' or 'student'")
    if payload.role == "teacher" and not config.ALLOW_TEACHER_SELF_REGISTRATION:
        raise HTTPException(403, "Teacher accounts are created by an administrator.")
    _check_password_policy(payload.password)

    existing = db.query(models.User).filter(models.User.email == payload.email).first()
    if existing:
        raise HTTPException(400, "Email already registered")

    user = models.User(
        name=payload.name,
        email=payload.email,
        hashed_password=auth.hash_password(payload.password),
        role=payload.role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    audit.record(db, user, "user.registered", "user", user.id, {"role": payload.role}, ip=_ip(request))
    return user


@router.post("/login", response_model=schemas.Token)
def login(request: Request, form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    ip = _ip(request)
    email = form_data.username

    wait = limiter.seconds_locked(ip, email)
    if wait:
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed login attempts. Try again in about {wait // 60 + 1} minute(s).",
            headers={"Retry-After": str(wait)},
        )

    user = db.query(models.User).filter(models.User.email == email).first()
    if not user or not auth.verify_password(form_data.password, user.hashed_password):
        limiter.record_failure(ip, email)
        audit.record(db, None, "login.failed", "user", email, ip=ip, actor_email=email)
        raise HTTPException(401, "Incorrect email or password")
    if not user.is_active:
        raise HTTPException(403, "This account has been deactivated. Contact your administrator.")

    limiter.record_success(ip, email)
    audit.record(db, user, "login.success", "user", user.id, ip=ip)
    token = auth.create_access_token({"sub": str(user.id), "role": user.role.value})
    return {"access_token": token, "token_type": "bearer", "user": user}


@router.get("/me", response_model=schemas.UserOut)
def me(current_user: models.User = Depends(auth.get_current_user)):
    return current_user


@router.post("/change-password")
def change_password(payload: schemas.ChangePasswordIn, request: Request,
                    db: Session = Depends(get_db),
                    current_user: models.User = Depends(auth.get_current_user)):
    if not auth.verify_password(payload.current_password, current_user.hashed_password):
        raise HTTPException(400, "Current password is incorrect")
    _check_password_policy(payload.new_password)
    if payload.new_password == payload.current_password:
        raise HTTPException(400, "New password must be different from the current one")
    current_user.hashed_password = auth.hash_password(payload.new_password)
    db.commit()
    audit.record(db, current_user, "password.changed", "user", current_user.id, ip=_ip(request))
    return {"ok": True}
