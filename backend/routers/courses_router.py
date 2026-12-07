"""
COGNIQ - Courses & Enrollment router

Scopes exams to a class/batch. A teacher creates a course, enrolls students
(one at a time or in bulk by email), and then schedules exams under that
course. Students only see exams for courses they're enrolled in - closing the
"every student sees every exam" gap in the earlier version.

Exams with no course_id (created before this feature existed, or a teacher
deliberately leaving one open) remain visible to every student - see
exams_router.list_exams for exactly how visibility is resolved.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from database import get_db
import audit
import models, schemas, auth

router = APIRouter(prefix="/courses", tags=["courses"])


def _out(course: models.Course, db: Session) -> dict:
    count = db.query(models.Enrollment).filter(models.Enrollment.course_id == course.id).count()
    return {
        "id": course.id, "name": course.name, "code": course.code,
        "description": course.description, "student_count": count,
        "created_at": course.created_at,
    }


@router.post("", response_model=schemas.CourseOut)
def create_course(payload: schemas.CourseIn, db: Session = Depends(get_db),
                   teacher: models.User = Depends(auth.require_teacher)):
    course = models.Course(name=payload.name, code=payload.code,
                            description=payload.description, teacher_id=teacher.id)
    db.add(course)
    db.commit()
    db.refresh(course)
    audit.record(db, teacher, "course.created", "course", course.id, {"name": course.name, "code": course.code})
    return _out(course, db)


@router.get("", response_model=List[schemas.CourseOut])
def list_courses(db: Session = Depends(get_db), teacher: models.User = Depends(auth.require_teacher)):
    courses = db.query(models.Course).filter(models.Course.teacher_id == teacher.id).all()
    return [_out(c, db) for c in courses]


@router.get("/{course_id}/roster", response_model=List[schemas.UserOut])
def course_roster(course_id: int, db: Session = Depends(get_db),
                   teacher: models.User = Depends(auth.require_teacher)):
    course = db.query(models.Course).filter(models.Course.id == course_id,
                                              models.Course.teacher_id == teacher.id).first()
    if not course:
        raise HTTPException(404, "Course not found")
    student_ids = [e.student_id for e in db.query(models.Enrollment).filter(
        models.Enrollment.course_id == course_id).all()]
    return db.query(models.User).filter(models.User.id.in_(student_ids)).all()


@router.post("/{course_id}/enroll")
def enroll_students(course_id: int, payload: schemas.EnrollIn, db: Session = Depends(get_db),
                     teacher: models.User = Depends(auth.require_teacher)):
    """
    Bulk-enroll by email. Emails that don't match a registered student are
    reported back rather than silently dropped or causing the whole request
    to fail - a teacher pasting a class list from a spreadsheet needs to know
    exactly which rows didn't match, not just a generic error.
    """
    course = db.query(models.Course).filter(models.Course.id == course_id,
                                              models.Course.teacher_id == teacher.id).first()
    if not course:
        raise HTTPException(404, "Course not found")

    enrolled, not_found, already = [], [], []
    for email in payload.emails:
        email = email.strip().lower()
        if not email:
            continue
        student = db.query(models.User).filter(
            models.User.email == email, models.User.role == models.Role.student
        ).first()
        if not student:
            not_found.append(email)
            continue
        exists = db.query(models.Enrollment).filter(
            models.Enrollment.course_id == course_id,
            models.Enrollment.student_id == student.id,
        ).first()
        if exists:
            already.append(email)
            continue
        db.add(models.Enrollment(course_id=course_id, student_id=student.id))
        enrolled.append(email)

    db.commit()
    audit.record(db, teacher, "course.enrolled", "course", course_id,
                 {"enrolled": len(enrolled), "already": len(already), "not_found": len(not_found)})
    return {"enrolled": enrolled, "already_enrolled": already, "not_found": not_found}


@router.delete("/{course_id}/enroll/{student_id}")
def unenroll(course_id: int, student_id: int, db: Session = Depends(get_db),
             teacher: models.User = Depends(auth.require_teacher)):
    course = db.query(models.Course).filter(models.Course.id == course_id,
                                              models.Course.teacher_id == teacher.id).first()
    if not course:
        raise HTTPException(404, "Course not found")
    db.query(models.Enrollment).filter(
        models.Enrollment.course_id == course_id,
        models.Enrollment.student_id == student_id,
    ).delete()
    db.commit()
    return {"ok": True}


@router.get("/mine", response_model=List[schemas.CourseOut])
def my_enrolled_courses(db: Session = Depends(get_db), student: models.User = Depends(auth.require_student)):
    """A student's own enrolled courses - used by the dashboard to explain why they see what they see."""
    enrollments = db.query(models.Enrollment).filter(models.Enrollment.student_id == student.id).all()
    courses = db.query(models.Course).filter(
        models.Course.id.in_([e.course_id for e in enrollments])
    ).all()
    return [_out(c, db) for c in courses]
