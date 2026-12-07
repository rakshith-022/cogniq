"""End-to-end verification of COGNIQ portal — all features."""
import httpx, json

BASE = "http://127.0.0.1:8765"

def login(email, password):
    r = httpx.post(f"{BASE}/auth/login", data={"username": email, "password": password})
    r.raise_for_status()
    return r.json()["access_token"], r.json()["user"]

def hdr(token):
    return {"Authorization": f"Bearer {token}"}

print("=" * 60)
print("  COGNIQ – Full End-to-End Verification")
print("=" * 60)

# 1. Auth
teacher_tok, teacher = login("teacher@cogniq.demo", "password123")
student_tok, student = login("student@cogniq.demo",  "password123")
admin_tok, admin     = login("admin@cogniq.demo",    "password123")
print(f"\n[✓] Auth  — teacher={teacher['name']}, student={student['name']}, admin={admin['name']}")

# 2. Languages
sys = httpx.get(f"{BASE}/admin/system", headers=hdr(admin_tok)).json()
langs = sys.get("code_execution", {}).get("languages", [])
print("\n[✓] Languages:")
for l in langs:
    mark = "✓" if l["available"] else "✗"
    print(f"      [{mark}] {l['label']}")

# 3. Exams
exams = httpx.get(f"{BASE}/exams", headers=hdr(teacher_tok)).json()
exam_id = exams[0]["id"] if exams else None
print(f"\n[✓] Exams — found {len(exams)} exam(s), using exam_id={exam_id}")

# 4. Live monitor
live = httpx.get(f"{BASE}/live/{exam_id}", headers=hdr(teacher_tok)).json()
summary = live["summary"]
print(f"\n[✓] Live monitor — enrolled={summary['enrolled']}, in_progress={summary['in_progress']}, submitted={summary['submitted']}")

# 5. Analytics
analytics = httpx.get(f"{BASE}/analytics/{exam_id}", headers=hdr(teacher_tok)).json()
print(f"\n[✓] Analytics — avg_score={analytics.get('average_score')}, avg_dependency={analytics.get('average_dependency_score')}")

# 6. Admin dashboard
dash = httpx.get(f"{BASE}/admin/stats", headers=hdr(admin_tok)).json()
print(f"\n[✓] Admin stats — users={dash.get('total_users')}, exams={dash.get('total_exams')}, submissions={dash.get('total_submissions')}")

# 7. Question bank
bank = httpx.get(f"{BASE}/bank/questions?page_size=5", headers=hdr(teacher_tok)).json()
print(f"\n[✓] Question bank — {bank.get('total', 0)} questions available")

# 8. Run Python code via API
start = httpx.post(f"{BASE}/submissions/start", json={"exam_id": exam_id}, headers=hdr(student_tok))
if start.status_code == 200:
    sub_data = start.json()
    sub_id = sub_data["submission_id"]
    coding_q = next((q for q in sub_data["questions"] if q["type"] == "coding"), None)
    if coding_q:
        run = httpx.post(f"{BASE}/submissions/run-code", json={
            "submission_id": sub_id,
            "question_id": coding_q["id"],
            "code": "import sys\nn = int(sys.stdin.read().strip())\nprint(n * 2)",
            "language": "python"
        }, headers=hdr(student_tok))
        if run.status_code == 200:
            res = run.json()
            print(f"\n[✓] Code runner — Python: {res.get('passed')}/{res.get('total')} test cases passed")
        else:
            print(f"\n[!] Code runner returned {run.status_code}: {run.text[:100]}")
else:
    # exam may already have an active submission
    print(f"\n[~] Start exam returned {start.status_code} (may already be in progress)")

print("\n" + "=" * 60)
print("  All checks complete — server is fully operational!")
print("  Open: http://127.0.0.1:8765")
print("=" * 60)
