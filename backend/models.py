"""
COGNIQ - Database Models

Core entities:
  User            - teacher or student
  Exam            - created by a teacher, has a schedule window
  Question        - belongs to an exam; mcq / subjective / coding
  ReferenceAnswer - one or more accepted model answers for subjective questions
                     (used by the semantic matching service)
  Submission      - one student's attempt at one exam
  AnswerAttempt    - one student's answer to one question within a submission
  TelemetryEvent   - raw behavioral events captured during the exam
                     (keystroke bursts, paste events, focus loss, etc.)
  ReviewVerdict    - teacher's manual decision on a flagged submission
"""
from sqlalchemy import (
    Column, Integer, String, Float, Boolean, ForeignKey, DateTime, Text, Enum
)
from sqlalchemy.orm import relationship
from datetime import datetime
import enum

from database import Base


class Role(str, enum.Enum):
    admin = "admin"
    teacher = "teacher"
    student = "student"


class QuestionType(str, enum.Enum):
    mcq = "mcq"
    subjective = "subjective"
    coding = "coding"


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    role = Column(Enum(Role), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    is_active = Column(Boolean, default=True)

    # Accessibility accommodation. A student using assistive input (screen
    # reader, dictation, switch access) legitimately produces telemetry that
    # looks like low-keystroke, high-paste behaviour. Flagging them for that
    # would be discrimination, so accommodated students are exempted from
    # behavioural scoring entirely and marked as such for the teacher.
    has_accommodation = Column(Boolean, default=False)
    accommodation_note = Column(Text, default="")
    # Extra time as a multiplier, e.g. 1.25 = 25% extra time.
    time_multiplier = Column(Float, default=1.0)


class Course(Base):
    """
    A batch/section a teacher teaches - e.g. "CS301 - Data Structures, Batch A".
    Exams are scoped to a course so a student only sees exams for courses
    they're actually enrolled in, instead of every exam on the platform.
    """
    __tablename__ = "courses"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    code = Column(String, nullable=False)          # e.g. "CS301-A"
    teacher_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    description = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)

    enrollments = relationship("Enrollment", back_populates="course", cascade="all, delete-orphan")
    exams = relationship("Exam", back_populates="course")


class Enrollment(Base):
    __tablename__ = "enrollments"
    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(Integer, ForeignKey("courses.id"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    enrolled_at = Column(DateTime, default=datetime.utcnow)

    course = relationship("Course", back_populates="enrollments")


class Exam(Base):
    __tablename__ = "exams"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    description = Column(Text, default="")
    teacher_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # Nullable for backward compatibility with exams created before courses
    # existed, and to allow a genuinely open/ungated exam if a teacher wants
    # one. A course-scoped exam is only visible to enrolled students.
    course_id = Column(Integer, ForeignKey("courses.id"), nullable=True, index=True)
    duration_minutes = Column(Integer, default=60)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    # Below-this-score submissions auto-pass the AI-review filter with no flag.
    # Above the upper threshold, they're flagged high risk. In between = borderline.
    borderline_low = Column(Float, default=30.0)
    borderline_high = Column(Float, default=70.0)
    created_at = Column(DateTime, default=datetime.utcnow)

    shuffle_questions = Column(Boolean, default=False)
    # Practice mode: everything runs (including scoring) but results carry no
    # academic weight. Gives students a safe place to see their own patterns.
    is_practice = Column(Boolean, default=False)
    # Results hidden from students until the teacher releases them.
    results_released = Column(Boolean, default=False)
    # Auto-purge raw telemetry this many days after the exam ends (data
    # minimisation - see the ethics section of the project report).
    telemetry_retention_days = Column(Integer, default=30)

    questions = relationship("Question", back_populates="exam", cascade="all, delete-orphan")
    submissions = relationship("Submission", back_populates="exam", cascade="all, delete-orphan")
    course = relationship("Course", back_populates="exams")


class Question(Base):
    __tablename__ = "questions"
    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey("exams.id"), nullable=False, index=True)
    type = Column(Enum(QuestionType), nullable=False)
    prompt = Column(Text, nullable=False)
    marks = Column(Float, default=1.0)
    order_index = Column(Integer, default=0)

    # MCQ-specific
    options_json = Column(Text, default="[]")   # JSON list of option strings
    correct_option_index = Column(Integer, nullable=True)

    # Coding-specific
    starter_code = Column(Text, default="")
    test_cases_json = Column(Text, default="[]")  # JSON list of {"input":..., "expected_output":...}
    language = Column(String, default="python")

    exam = relationship("Exam", back_populates="questions")
    reference_answers = relationship("ReferenceAnswer", back_populates="question", cascade="all, delete-orphan")


class ReferenceAnswer(Base):
    """Model answers used for semantic-similarity grading of subjective questions."""
    __tablename__ = "reference_answers"
    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(Integer, ForeignKey("questions.id"), nullable=False, index=True)
    text = Column(Text, nullable=False)

    question = relationship("Question", back_populates="reference_answers")


class Submission(Base):
    __tablename__ = "submissions"
    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey("exams.id"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    started_at = Column(DateTime, default=datetime.utcnow)
    submitted_at = Column(DateTime, nullable=True)
    status = Column(String, default="in_progress")  # in_progress | submitted | reviewed

    total_score = Column(Float, default=0.0)
    max_score = Column(Float, default=0.0)

    # Composite AI-dependency score (0-100), computed at submission time.
    dependency_score = Column(Float, nullable=True)
    dependency_band = Column(String, nullable=True)   # low | borderline | high
    dependency_breakdown_json = Column(Text, default="{}")  # per-signal contributions

    # Highest similarity found against any other student's answers on this exam.
    peer_similarity_score = Column(Float, nullable=True)
    # True when the student had an accommodation, so behavioural scoring was skipped.
    scoring_exempt = Column(Boolean, default=False)
    auto_submitted = Column(Boolean, default=False)   # submitted by the server on timeout
    telemetry_purged = Column(Boolean, default=False)
    # Live invigilation: a cheap heartbeat (one UPDATE every few seconds)
    # rather than inserting a telemetry row each time, so the live monitor
    # costs almost nothing and works across multiple server processes.
    last_seen_at = Column(DateTime, nullable=True)
    current_question_id = Column(Integer, nullable=True)

    exam = relationship("Exam", back_populates="submissions")
    answers = relationship("AnswerAttempt", back_populates="submission", cascade="all, delete-orphan")
    events = relationship("TelemetryEvent", back_populates="submission", cascade="all, delete-orphan")
    verdict = relationship("ReviewVerdict", back_populates="submission", uselist=False, cascade="all, delete-orphan")


class AnswerAttempt(Base):
    __tablename__ = "answer_attempts"
    id = Column(Integer, primary_key=True, index=True)
    submission_id = Column(Integer, ForeignKey("submissions.id"), nullable=False, index=True)
    question_id = Column(Integer, ForeignKey("questions.id"), nullable=False, index=True)

    answer_text = Column(Text, default="")
    selected_option_index = Column(Integer, nullable=True)
    # Coding questions: the language the student actually chose, which may
    # differ from the question's default. Grading must compile with THIS.
    chosen_language = Column(String, nullable=True)

    is_correct = Column(Boolean, nullable=True)
    similarity_score = Column(Float, nullable=True)   # for subjective, semantic similarity 0-1
    awarded_marks = Column(Float, default=0.0)

    # Teacher override of the auto-grade. The auto value is never overwritten,
    # so a teacher can always see what the system said versus what they decided.
    auto_awarded_marks = Column(Float, nullable=True)
    manual_override = Column(Boolean, default=False)
    manual_comment = Column(Text, default="")

    # Per-question behavioral aggregates (filled from telemetry at grading time)
    keystroke_count = Column(Integer, default=0)
    paste_char_count = Column(Integer, default=0)
    revision_count = Column(Integer, default=0)      # number of significant edit/delete bursts
    time_spent_seconds = Column(Float, default=0.0)
    run_count = Column(Integer, default=0)            # for coding: number of "run/compile" clicks

    submission = relationship("Submission", back_populates="answers")


class TelemetryEvent(Base):
    """
    Raw behavioral event stream captured client-side during the exam.
    Batched and POSTed periodically by the frontend telemetry.js module.
    """
    __tablename__ = "telemetry_events"
    id = Column(Integer, primary_key=True, index=True)
    submission_id = Column(Integer, ForeignKey("submissions.id"), nullable=False, index=True)
    question_id = Column(Integer, ForeignKey("questions.id"), nullable=True, index=True)

    event_type = Column(String, nullable=False)
    # keystroke | paste | delete_burst | focus_loss | focus_return |
    # tab_hidden | run_code | fullscreen_exit | submit_answer

    payload_json = Column(Text, default="{}")  # e.g. {"char_count": 240} for paste
    client_timestamp = Column(DateTime, default=datetime.utcnow)
    server_timestamp = Column(DateTime, default=datetime.utcnow)

    submission = relationship("Submission", back_populates="events")


class QuestionBankItem(Base):
    """
    A reusable, pre-authored question a teacher can drop into any exam instead
    of writing one from scratch. This is what makes scheduling an exam fast:
    browse by topic, pick items, done - rather than typing every prompt,
    every distractor, and every reference answer by hand each time.

    Bank items carry real reference-quality content (correct options,
    multiple acceptable phrasings for subjective answers, real test cases for
    coding problems) - the same fields a hand-authored question would have,
    just reusable across exams and teachers.
    """
    __tablename__ = "question_bank_items"
    id = Column(Integer, primary_key=True, index=True)
    topic = Column(String, nullable=False, index=True)       # e.g. "Data Structures & Algorithms"
    difficulty = Column(String, default="medium")              # easy | medium | hard
    type = Column(Enum(QuestionType), nullable=False)
    prompt = Column(Text, nullable=False)
    suggested_marks = Column(Float, default=5.0)

    options_json = Column(Text, default="[]")
    correct_option_index = Column(Integer, nullable=True)

    reference_answers_json = Column(Text, default="[]")        # list of acceptable phrasings

    starter_code = Column(Text, default="")
    language = Column(String, default="python")
    test_cases_json = Column(Text, default="[]")

    created_by = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # null = built-in seed content
    is_public = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class ReviewVerdict(Base):
    """Teacher's manual decision on a flagged (borderline/high) submission."""
    __tablename__ = "review_verdicts"
    id = Column(Integer, primary_key=True, index=True)
    submission_id = Column(Integer, ForeignKey("submissions.id"), unique=True, nullable=False)
    reviewer_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    decision = Column(String, nullable=False)  # genuine | ai_assisted | inconclusive
    comment = Column(Text, nullable=False)      # mandatory justification - audit trail
    penalty_applied = Column(Boolean, default=False)
    reviewed_at = Column(DateTime, default=datetime.utcnow)

    submission = relationship("Submission", back_populates="verdict")


class AuditLog(Base):
    """
    Append-only record of security- and grade-relevant actions: logins,
    verdicts, re-grades, publishing, account changes, purges. actor_id is
    deliberately NOT a foreign key - the log must outlive the account it
    describes.
    """
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    actor_id = Column(Integer, nullable=True, index=True)
    actor_email = Column(String, default="")
    actor_role = Column(String, default="")
    action = Column(String, nullable=False, index=True)
    target_type = Column(String, default="")
    target_id = Column(String, default="")
    detail_json = Column(Text, default="{}")
    ip_address = Column(String, default="")
