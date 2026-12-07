"""
COGNIQ - Demo data seeder.

Run with:  python seed.py
Creates a demo teacher, a demo student, and one sample exam with all three
question types (MCQ, subjective, coding) so you can log in and demo
immediately without manually creating everything through the UI.
"""
import sys
import config
if config.IS_PRODUCTION and "--force" not in sys.argv:
    sys.exit("Refusing to create DEMO accounts (known passwords) with COGNIQ_ENV=production.\n"
             "Create your real first admin with:  python create_admin.py --email you@college.edu --name \"Your Name\"\n"
             "(pass --force to seed demo data anyway - only do that on a throwaway instance).")
from datetime import datetime, timedelta
import json

from database import SessionLocal, engine, Base
import models
import auth

Base.metadata.create_all(bind=engine)
db = SessionLocal()

TEACHER_EMAIL = "teacher@cogniq.demo"
STUDENT_EMAIL = "student@cogniq.demo"
DEMO_PASSWORD = "password123"


def get_or_create_user(name, email, role):
    user = db.query(models.User).filter(models.User.email == email).first()
    if user:
        return user
    user = models.User(name=name, email=email, hashed_password=auth.hash_password(DEMO_PASSWORD), role=role)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


ADMIN_EMAIL = "admin@cogniq.demo"

admin = get_or_create_user("Demo Admin", ADMIN_EMAIL, models.Role.admin)
teacher = get_or_create_user("Demo Teacher", TEACHER_EMAIL, models.Role.teacher)
student = get_or_create_user("Demo Student", STUDENT_EMAIL, models.Role.student)

# A student with an accessibility accommodation, to demo the exemption path.
accom = get_or_create_user("Priya (accommodation)", "priya@cogniq.demo", models.Role.student)
if not accom.has_accommodation:
    accom.has_accommodation = True
    accom.accommodation_note = "Uses dictation software; extra time approved by disability services."
    accom.time_multiplier = 1.25
    db.commit()

existing_exam = db.query(models.Exam).filter(models.Exam.title == "COGNIQ Demo Exam").first()
if not existing_exam:
    exam = models.Exam(
        title="COGNIQ Demo Exam",
        description="Sample exam covering MCQ, subjective, and coding question types.",
        teacher_id=teacher.id,
        duration_minutes=45,
        start_time=datetime.utcnow() - timedelta(minutes=5),
        end_time=datetime.utcnow() + timedelta(days=7),
        borderline_low=30,
        borderline_high=70,
    )
    db.add(exam)
    db.flush()

    q1 = models.Question(
        exam_id=exam.id, type=models.QuestionType.mcq,
        prompt="What is the time complexity of binary search on a sorted array of n elements?",
        marks=2, order_index=1,
        options_json=json.dumps(["O(n)", "O(log n)", "O(n log n)", "O(1)"]),
        correct_option_index=1,
    )
    db.add(q1)

    q2 = models.Question(
        exam_id=exam.id, type=models.QuestionType.subjective,
        prompt="Explain, in your own words, the difference between a process and a thread.",
        marks=5, order_index=2,
    )
    db.add(q2)
    db.flush()
    db.add(models.ReferenceAnswer(
        question_id=q2.id,
        text="A process is an independent program with its own memory space, while a thread is a lightweight "
             "unit of execution within a process that shares memory with other threads in the same process."
    ))
    db.add(models.ReferenceAnswer(
        question_id=q2.id,
        text="Processes are isolated and have separate address spaces; threads run inside a process and share "
             "its resources, making thread communication faster but less safe than inter-process communication."
    ))

    q3 = models.Question(
        exam_id=exam.id, type=models.QuestionType.coding,
        prompt="Write a Python program that reads an integer n from stdin and prints its factorial.",
        marks=8, order_index=3,
        starter_code="n = int(input())\n# your code here\n",
        language="python",
        test_cases_json=json.dumps([
            {"input": "5", "expected_output": "120"},
            {"input": "0", "expected_output": "1"},
            {"input": "7", "expected_output": "5040"},
        ]),
    )
    db.add(q3)

    db.commit()
    print("Seeded demo exam with 3 questions.")
else:
    print("Demo exam already exists, skipping.")

print("\n--- Demo credentials ---")
print(f"Teacher login: {TEACHER_EMAIL} / {DEMO_PASSWORD}")
print(f"Student login: {STUDENT_EMAIL} / {DEMO_PASSWORD}")
print(f"Admin login:   {ADMIN_EMAIL} / {DEMO_PASSWORD}")
print(f"Accommodated:  priya@cogniq.demo / {DEMO_PASSWORD}")

db.close()

# Also populate the question bank - a fresh `python seed.py` should leave you
# with a genuinely usable demo, not one you have to run two scripts to get.
import subprocess
subprocess.run(["python", "seed_bank.py"])
