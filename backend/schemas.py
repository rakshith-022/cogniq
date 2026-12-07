from pydantic import BaseModel, EmailStr, PlainSerializer
from typing import Optional, List, Dict, Any, Annotated
from datetime import datetime, timezone


def _serialize_utc(dt: datetime) -> str:
    """See dt_utils.utc_iso - same fix, applied at the Pydantic field level
    so every schema that returns a stored (naive-UTC) datetime automatically
    gets an explicit 'Z' suffix instead of an ambiguous bare timestamp."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat() + "Z"


# Drop-in replacement for `datetime` on any OUTPUT schema field. Input fields
# (what the teacher submits when creating an exam) keep plain `datetime` -
# Pydantic already parses an incoming ISO string with a 'Z'/offset correctly
# regardless, the bug is only on the way out.
UTCDateTime = Annotated[datetime, PlainSerializer(_serialize_utc, return_type=str)]


# ---------- Auth ----------
class UserCreate(BaseModel):
    name: str
    email: EmailStr
    password: str
    role: str  # "teacher" | "student"


class UserOut(BaseModel):
    id: int
    name: str
    email: str
    role: str

    class Config:
        from_attributes = True


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------- Exam / Question authoring ----------
class ReferenceAnswerIn(BaseModel):
    text: str


class QuestionIn(BaseModel):
    type: str  # mcq | subjective | coding
    prompt: str
    marks: float = 1.0
    order_index: int = 0
    options: Optional[List[str]] = None
    correct_option_index: Optional[int] = None
    starter_code: Optional[str] = ""
    test_cases: Optional[List[Dict[str, str]]] = None  # [{"input":"", "expected_output":""}]
    language: Optional[str] = "python"
    reference_answers: Optional[List[str]] = None


class QuestionOut(BaseModel):
    id: int
    type: str
    prompt: str
    marks: float
    order_index: int
    options: List[str] = []
    starter_code: str = ""
    language: str = "python"
    # correct_option_index / test_cases / reference_answers intentionally
    # withheld from the student-facing schema (see routers/exams.py)

    class Config:
        from_attributes = True


class BankItemOut(BaseModel):
    id: int
    topic: str
    difficulty: str
    type: str
    prompt: str
    suggested_marks: float
    options: List[str] = []
    correct_option_index: Optional[int] = None
    reference_answers: List[str] = []
    starter_code: str = ""
    language: str = "python"
    test_cases: List[Dict[str, str]] = []
    is_public: bool = True

    class Config:
        from_attributes = True


class BankItemIn(BaseModel):
    topic: str
    difficulty: str = "medium"
    type: str
    prompt: str
    suggested_marks: float = 5.0
    options: Optional[List[str]] = None
    correct_option_index: Optional[int] = None
    reference_answers: Optional[List[str]] = None
    starter_code: Optional[str] = ""
    language: Optional[str] = "python"
    test_cases: Optional[List[Dict[str, str]]] = None
    is_public: bool = True


class CourseIn(BaseModel):
    name: str
    code: str
    description: str = ""


class CourseOut(BaseModel):
    id: int
    name: str
    code: str
    description: str
    student_count: int
    created_at: UTCDateTime

    class Config:
        from_attributes = True


class EnrollIn(BaseModel):
    emails: List[str]


class ExamCreate(BaseModel):
    title: str
    description: str = ""
    course_id: Optional[int] = None
    duration_minutes: int = 60
    start_time: datetime
    end_time: datetime
    borderline_low: float = 30.0
    borderline_high: float = 70.0
    shuffle_questions: bool = False
    is_practice: bool = False
    telemetry_retention_days: int = 30
    questions: List[QuestionIn] = []


class ExamOut(BaseModel):
    id: int
    title: str
    description: str
    course_id: Optional[int] = None
    course_name: Optional[str] = None
    duration_minutes: int
    start_time: UTCDateTime
    end_time: UTCDateTime
    results_released: bool = False
    shuffle_questions: bool = False
    is_practice: bool = False
    borderline_low: Optional[float] = None
    borderline_high: Optional[float] = None
    question_count: Optional[int] = None
    submission_count: Optional[int] = None

    class Config:
        from_attributes = True


# ---------- Taking the exam ----------
class StartExamResponse(BaseModel):
    submission_id: int
    exam: ExamOut
    questions: List[QuestionOut]
    deadline: UTCDateTime
    is_practice: bool = False


class AnswerSubmit(BaseModel):
    question_id: int
    answer_text: Optional[str] = ""
    selected_option_index: Optional[int] = None
    language: Optional[str] = None   # coding questions: student's chosen language


class TelemetryBatchEvent(BaseModel):
    question_id: Optional[int] = None
    event_type: str
    payload: Dict[str, Any] = {}
    client_timestamp: Optional[datetime] = None


class TelemetryBatch(BaseModel):
    submission_id: int
    events: List[TelemetryBatchEvent]


class CodeRunRequest(BaseModel):
    submission_id: int
    question_id: int
    code: str
    language: str = "python"


class SubmitExamRequest(BaseModel):
    submission_id: int


# ---------- Review / analytics ----------
class RegradeIn(BaseModel):
    marks: float
    comment: Optional[str] = ""


class AccommodationIn(BaseModel):
    has_accommodation: bool
    note: Optional[str] = ""
    time_multiplier: float = 1.0


class ReviewVerdictIn(BaseModel):
    decision: str  # genuine | ai_assisted | inconclusive
    comment: str
    penalty_applied: bool = False


class SubmissionSummaryOut(BaseModel):
    id: int
    exam_id: Optional[int] = None
    exam_title: Optional[str] = None
    student_name: str
    student_email: str
    status: str
    total_score: Optional[float]
    max_score: Optional[float]
    dependency_score: Optional[float]
    dependency_band: Optional[str]
    submitted_at: Optional[UTCDateTime]

    class Config:
        from_attributes = True


class SubmissionDetailOut(BaseModel):
    id: int
    results_released: bool = True
    dependency_score: Optional[float]
    dependency_band: Optional[str]
    dependency_breakdown: Dict[str, Any]
    total_score: Optional[float]
    max_score: Optional[float]
    per_question: List[Dict[str, Any]]
    verdict: Optional[Dict[str, Any]] = None


# ---------- Account management / admin ----------
class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


class HeartbeatIn(BaseModel):
    submission_id: int
    question_id: Optional[int] = None


class AdminUserCreate(BaseModel):
    name: str
    email: EmailStr
    role: str = "student"
    password: Optional[str] = None   # omitted -> a temporary one is generated


class AdminPasswordReset(BaseModel):
    new_password: Optional[str] = None


class AdminRoleChange(BaseModel):
    role: str
