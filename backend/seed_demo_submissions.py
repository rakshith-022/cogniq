"""
COGNIQ — Populate realistic demo submissions so analytics pages have data.
Run AFTER seed.py, BEFORE taking screenshots.
"""
import sys, os, json, random
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))
os.chdir(os.path.dirname(__file__))

import config
from database import SessionLocal, engine, Base
import models, auth

Base.metadata.create_all(bind=engine)
db = SessionLocal()

DEMO_PASSWORD = "password123"

# ── Ensure we have enough students ──────────────────────────────────────────
student_names = [
    ("Demo Student", "student@cogniq.demo"),
    ("Priya (accommodation)", "priya@cogniq.demo"),
    ("Aarav Mehta", "aarav@cogniq.demo"),
    ("Sneha Rao", "sneha@cogniq.demo"),
    ("Karthik Dev", "karthik@cogniq.demo"),
    ("Meera Joshi", "meera@cogniq.demo"),
]

students = []
for name, email in student_names:
    user = db.query(models.User).filter(models.User.email == email).first()
    if not user:
        user = models.User(
            name=name, email=email,
            hashed_password=auth.hash_password(DEMO_PASSWORD),
            role=models.Role.student,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    students.append(user)

teacher = db.query(models.User).filter(models.User.email == "teacher@cogniq.demo").first()
exam = db.query(models.Exam).filter(models.Exam.title == "COGNIQ Demo Exam").first()
if not exam:
    print("ERROR: run seed.py first"); sys.exit(1)

questions = db.query(models.Question).filter(models.Question.exam_id == exam.id)\
              .order_by(models.Question.order_index).all()

print(f"Exam: {exam.title} (id={exam.id}), {len(questions)} questions")

# ── Simulated student profiles ──────────────────────────────────────────────
# Each profile describes a different student archetype for realistic data
profiles = [
    # (email, dep_score, band, mcq_correct, subj_sim, coding_pass, behavior)
    {
        "email": "student@cogniq.demo",
        "dep_score": 22, "band": "low",
        "mcq_correct": True, "subj_sim": 0.72, "coding_passed": 3,
        "keystrokes": 480, "paste_chars": 0, "revisions": 12,
        "time_spent": 1800, "focus_losses": 0,
        "subj_answer": "A process is an independent program in execution with its own memory address space. A thread is a lightweight unit of execution that shares the process's memory with other threads. Context switching between threads is faster, but threads are less isolated.",
        "code_answer": 'n = int(input())\nresult = 1\nfor i in range(1, n + 1):\n    result *= i\nprint(result)\n',
    },
    {
        "email": "priya@cogniq.demo",
        "dep_score": None, "band": None, "scoring_exempt": True,
        "mcq_correct": True, "subj_sim": 0.81, "coding_passed": 3,
        "keystrokes": 60, "paste_chars": 340, "revisions": 2,
        "time_spent": 2100, "focus_losses": 0,
        "subj_answer": "Processes have separate memory spaces and run independently. Threads exist within a process and share its resources, making inter-thread communication faster but requiring synchronization mechanisms like mutexes to avoid race conditions.",
        "code_answer": 'import math\nn = int(input())\nprint(math.factorial(n))\n',
    },
    {
        "email": "aarav@cogniq.demo",
        "dep_score": 65, "band": "borderline",
        "mcq_correct": True, "subj_sim": 0.88, "coding_passed": 2,
        "keystrokes": 120, "paste_chars": 280, "revisions": 3,
        "time_spent": 900, "focus_losses": 4,
        "subj_answer": "A process is an isolated program with its own memory. A thread is a lightweight process within a process. Threads share memory, processes don't. Threads are faster to create and context switch. IPC is needed between processes but threads can communicate through shared memory directly.",
        "code_answer": 'n = int(input())\nfact = 1\nfor i in range(2, n+1):\n    fact = fact * i\nprint(fact)\n',
    },
    {
        "email": "sneha@cogniq.demo",
        "dep_score": 15, "band": "low",
        "mcq_correct": False, "subj_sim": 0.55, "coding_passed": 3,
        "keystrokes": 620, "paste_chars": 0, "revisions": 18,
        "time_spent": 2400, "focus_losses": 1,
        "subj_answer": "Process and thread are different. A process runs on its own and has its own memory. If one crashes the other processes don't get affected. A thread runs inside a process and they share memory so they can communicate easily but if one crashes it might bring down the whole process.",
        "code_answer": 'n = int(input())\ndef factorial(x):\n    if x <= 1:\n        return 1\n    return x * factorial(x - 1)\nprint(factorial(n))\n',
    },
    {
        "email": "karthik@cogniq.demo",
        "dep_score": 82, "band": "high",
        "mcq_correct": True, "subj_sim": 0.95, "coding_passed": 3,
        "keystrokes": 40, "paste_chars": 520, "revisions": 1,
        "time_spent": 420, "focus_losses": 7,
        "subj_answer": "A process is an independent program with its own memory space, while a thread is a lightweight unit of execution within a process that shares memory with other threads in the same process. Processes are isolated and have separate address spaces; threads run inside a process and share its resources, making thread communication faster but less safe than inter-process communication.",
        "code_answer": 'n = int(input())\nresult = 1\nfor i in range(1, n + 1):\n    result *= i\nprint(result)\n',
    },
    {
        "email": "meera@cogniq.demo",
        "dep_score": 45, "band": "borderline",
        "mcq_correct": True, "subj_sim": 0.62, "coding_passed": 1,
        "keystrokes": 290, "paste_chars": 150, "revisions": 8,
        "time_spent": 1500, "focus_losses": 3,
        "subj_answer": "Processes are heavyweight, each with their own memory allocation. Threads are lightweight because they share the address space. Multiple threads can run concurrently within a process. The OS schedules processes, but thread scheduling can be done in user space too.",
        "code_answer": 'n = int(input())\nf = 1\nfor i in range(1, n+1):\n    f *= i\nprint(f)\n',
    },
]

# ── Create submissions ──────────────────────────────────────────────────────
for prof in profiles:
    student = db.query(models.User).filter(models.User.email == prof["email"]).first()
    if not student:
        continue

    # Skip if already submitted
    existing = db.query(models.Submission).filter(
        models.Submission.exam_id == exam.id,
        models.Submission.student_id == student.id,
        models.Submission.status == "submitted",
    ).first()
    if existing:
        print(f"  {student.name}: already submitted, skipping")
        continue

    # Delete any in-progress submission
    db.query(models.Submission).filter(
        models.Submission.exam_id == exam.id,
        models.Submission.student_id == student.id,
    ).delete()
    db.commit()

    started = datetime.utcnow() - timedelta(hours=random.randint(1, 5))
    finished = started + timedelta(seconds=prof["time_spent"])

    is_exempt = prof.get("scoring_exempt", False)
    sub = models.Submission(
        exam_id=exam.id,
        student_id=student.id,
        started_at=started,
        submitted_at=finished,
        status="submitted",
        dependency_score=prof["dep_score"],
        dependency_band=prof["band"],
        dependency_breakdown_json=json.dumps({
            "paste_ratio": round(prof["paste_chars"] / max(prof["keystrokes"] + prof["paste_chars"], 1), 2),
            "keystroke_rate": round(prof["keystrokes"] / max(prof["time_spent"] / 60, 1), 1),
            "focus_loss_count": prof["focus_losses"],
            "revision_density": round(prof["revisions"] / max(prof["time_spent"] / 300, 1), 2),
            "time_pressure": round(max(0, 1 - prof["time_spent"] / (exam.duration_minutes * 60)), 2),
        }),
        scoring_exempt=is_exempt,
    )
    db.add(sub)
    db.flush()

    total_score = 0.0
    max_score = 0.0

    for q in questions:
        aa = models.AnswerAttempt(
            submission_id=sub.id,
            question_id=q.id,
            keystroke_count=prof["keystrokes"] // len(questions),
            paste_char_count=prof["paste_chars"] // len(questions),
            revision_count=prof["revisions"] // len(questions),
            time_spent_seconds=prof["time_spent"] / len(questions),
        )

        if q.type == models.QuestionType.mcq:
            if prof["mcq_correct"]:
                aa.selected_option_index = q.correct_option_index
                aa.is_correct = True
                aa.awarded_marks = q.marks
                aa.auto_awarded_marks = q.marks
            else:
                aa.selected_option_index = (q.correct_option_index + 1) % 4
                aa.is_correct = False
                aa.awarded_marks = 0
                aa.auto_awarded_marks = 0
        elif q.type == models.QuestionType.subjective:
            aa.answer_text = prof["subj_answer"]
            aa.similarity_score = prof["subj_sim"]
            aa.awarded_marks = round(q.marks * prof["subj_sim"], 1)
            aa.auto_awarded_marks = aa.awarded_marks
        elif q.type == models.QuestionType.coding:
            aa.answer_text = prof["code_answer"]
            aa.chosen_language = "python"
            tc = json.loads(q.test_cases_json) if q.test_cases_json else []
            ratio = prof["coding_passed"] / max(len(tc), 1)
            aa.awarded_marks = round(q.marks * ratio, 1)
            aa.auto_awarded_marks = aa.awarded_marks
            aa.run_count = random.randint(1, 5)

        total_score += aa.awarded_marks
        max_score += q.marks
        db.add(aa)

    sub.total_score = total_score
    sub.max_score = max_score

    # Add telemetry events
    event_types = ["keystroke"] * (prof["keystrokes"] // 20) + \
                  ["paste"] * (prof["paste_chars"] // 80) + \
                  ["focus_loss"] * prof["focus_losses"] + \
                  ["tab_hidden"] * (prof["focus_losses"] // 2) + \
                  ["run_code"] * random.randint(0, 3)
    for i, etype in enumerate(event_types[:50]):  # cap at 50 events for demo
        evt = models.TelemetryEvent(
            submission_id=sub.id,
            question_id=questions[i % len(questions)].id,
            event_type=etype,
            payload_json=json.dumps({"count": random.randint(5, 30)}),
            client_timestamp=started + timedelta(seconds=i * 30),
            server_timestamp=started + timedelta(seconds=i * 30 + 1),
        )
        db.add(evt)

    db.commit()
    print(f"  {student.name}: submitted (score={total_score}/{max_score}, dep={prof['dep_score']}, band={prof['band']})")

# ── Add a review verdict for the high-risk student ──────────────────────────
karthik_sub = db.query(models.Submission).join(models.User).filter(
    models.User.email == "karthik@cogniq.demo",
    models.Submission.exam_id == exam.id,
).first()
if karthik_sub and not karthik_sub.verdict:
    verdict = models.ReviewVerdict(
        submission_id=karthik_sub.id,
        reviewer_id=teacher.id,
        decision="ai_assisted",
        comment="Very high paste ratio (93%), near-identical match to the reference answer, completed in 7 minutes with 7 focus losses. The behavioral pattern strongly suggests external generation.",
    )
    db.add(verdict)
    karthik_sub.status = "reviewed"
    db.commit()
    print(f"  Karthik: verdict set to ai_assisted")

# ── Add a verdict for a borderline student cleared as genuine ───────────────
aarav_sub = db.query(models.Submission).join(models.User).filter(
    models.User.email == "aarav@cogniq.demo",
    models.Submission.exam_id == exam.id,
).first()
if aarav_sub and not aarav_sub.verdict:
    verdict = models.ReviewVerdict(
        submission_id=aarav_sub.id,
        reviewer_id=teacher.id,
        decision="genuine",
        comment="Student showed focus losses but answer content is original and the similarity is to the reference, not to peers. Borderline score driven by a few tab switches — likely checking a formula. Cleared.",
    )
    db.add(verdict)
    aarav_sub.status = "reviewed"
    db.commit()
    print(f"  Aarav: verdict set to genuine (cleared)")

# ── Publish results so student insights page shows data ─────────────────────
exam.results_released = True
db.commit()
print(f"\n✅ Results published. {len(profiles)} demo submissions created.")

db.close()
