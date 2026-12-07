#!/usr/bin/env python3
"""
COGNIQ load test - simulates a class sitting an exam.

    python tools/load_test.py --students 100 --base-url http://127.0.0.1:8000

What it does:
  1. As admin, bulk-imports N student accounts and creates a teacher.
  2. As the teacher, creates an exam (2 MCQ + 1 subjective + 1 coding question).
  3. Releases all N students at the SAME instant (the worst case: everyone logs
     in and starts at the moment the exam opens). Each then: logs in, starts,
     does several rounds of heartbeat + telemetry batch + autosave, and submits
     (which grades MCQ, semantic-matches the essay, and RUNS the code).
  4. Afterwards times the teacher-side heavy endpoints (live view, gradebook,
     collusion comparison) with all N submissions present.

It reports per-endpoint latency percentiles and error counts. It talks to a
running server over HTTP, so it measures the real stack. Numbers depend on the
machine, database, and worker count - run it against YOUR setup.

Use only against a server you own: it creates accounts and an exam.
"""
import argparse
import csv
import io
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

PASSWORD = "loadtest-pass-1"


class Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.times = {}
        self.errors = {}

    def add(self, label, seconds, ok=True):
        with self.lock:
            self.times.setdefault(label, []).append(seconds)
            if not ok:
                self.errors[label] = self.errors.get(label, 0) + 1


def timed(rec, label, fn, *a, **kw):
    t0 = time.perf_counter()
    try:
        r = fn(*a, **kw)
        ok = r.status_code < 400
    except Exception:
        rec.add(label, time.perf_counter() - t0, False)
        return None
    rec.add(label, time.perf_counter() - t0, ok)
    return r if ok else None


def pct(values, p):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def report(rec, wall, title):
    print(f"\n{title}")
    print(f"{'endpoint':<26}{'n':>6}{'p50 ms':>9}{'p95 ms':>9}{'max ms':>9}{'errors':>8}")
    print("-" * 67)
    total = 0
    for label, vals in rec.times.items():
        total += len(vals)
        print(f"{label:<26}{len(vals):>6}{pct(vals, 50)*1000:>9.0f}{pct(vals, 95)*1000:>9.0f}"
              f"{max(vals)*1000:>9.0f}{rec.errors.get(label, 0):>8}")
    print("-" * 67)
    print(f"{total} requests in {wall:.1f}s  ->  {total / wall:.1f} requests/sec,  "
          f"{sum(rec.errors.values())} errors")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--students", type=int, default=50)
    ap.add_argument("--rounds", type=int, default=4, help="heartbeat+telemetry+autosave cycles per student")
    ap.add_argument("--prelogin", action="store_true",
                    help="log everyone in BEFORE the exam opens (how real classes behave), then measure the exam itself")
    ap.add_argument("--admin-email", default="admin@cogniq.demo")
    ap.add_argument("--admin-password", default="password123")
    args = ap.parse_args()
    B, N = args.base_url.rstrip("/"), args.students
    run_id = int(time.time())

    def login(email, pw):
        r = requests.post(f"{B}/auth/login", data={"username": email, "password": pw}, timeout=60)
        r.raise_for_status()
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    print(f"Preparing {N} students against {B} ...")
    admin = login(args.admin_email, args.admin_password)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["name", "email", "role", "password"])
    emails = [f"load{run_id}_{i}@loadtest.edu" for i in range(N)]
    for i, e in enumerate(emails):
        w.writerow([f"Load Student {i}", e, "student", PASSWORD])
    t0 = time.perf_counter()
    r = requests.post(f"{B}/admin/users/import", headers=admin, timeout=600,
                      files={"file": ("load.csv", buf.getvalue(), "text/csv")})
    r.raise_for_status()
    print(f"  bulk import of {len(r.json()['created'])} accounts took {time.perf_counter() - t0:.1f}s")

    t_email = f"loadteacher{run_id}@loadtest.edu"
    requests.post(f"{B}/admin/users", headers=admin, timeout=60,
                  json={"name": "Load Teacher", "email": t_email, "role": "teacher", "password": PASSWORD}).raise_for_status()
    teacher = login(t_email, PASSWORD)
    now = datetime.now(timezone.utc)
    exam = requests.post(f"{B}/exams", headers=teacher, timeout=60, json={
        "title": f"Load test {run_id}", "duration_minutes": 60,
        "start_time": (now - timedelta(minutes=1)).isoformat(), "end_time": (now + timedelta(hours=2)).isoformat(),
        "questions": [
            {"type": "mcq", "prompt": "2+2?", "marks": 2, "order_index": 1, "options": ["3", "4"], "correct_option_index": 1},
            {"type": "mcq", "prompt": "Capital of France?", "marks": 2, "order_index": 2, "options": ["Paris", "Rome"], "correct_option_index": 0},
            {"type": "subjective", "prompt": "Explain process vs thread.", "marks": 5, "order_index": 3,
             "reference_answers": ["A process has its own memory space while threads share the memory of their process."]},
            {"type": "coding", "prompt": "Print double the input.", "marks": 5, "order_index": 4, "language": "python",
             "test_cases": [{"input": "3", "expected_output": "6"}, {"input": "10", "expected_output": "20"}]},
        ]}).json()
    eid = exam["id"]

    rec = Recorder()
    barrier = threading.Barrier(N)

    tokens = {}
    if args.prelogin:
        print("Pre-exam login phase (8 at a time) ...")
        pre = Recorder()
        def pre_login(i):
            r = timed(pre, "POST /auth/login (pre-exam)", requests.post, f"{B}/auth/login",
                      data={"username": emails[i], "password": PASSWORD}, timeout=120)
            if r:
                tokens[i] = r.json()["access_token"]
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(pre_login, range(N)))
        report(pre, time.perf_counter() - t0, "=== login phase (spread out, before the exam) ===")

    def student(i):
        s = requests.Session()
        barrier.wait()                                     # everyone starts at once
        if args.prelogin:
            if i not in tokens:
                return
            h = {"Authorization": "Bearer " + tokens[i]}
        else:
            r = timed(rec, "POST /auth/login", s.post, f"{B}/auth/login", data={"username": emails[i], "password": PASSWORD}, timeout=120)
            if not r:
                return
            h = {"Authorization": "Bearer " + r.json()["access_token"]}
        r = timed(rec, "POST /submissions/start", s.post, f"{B}/submissions/start/{eid}", headers=h, timeout=120)
        if not r:
            return
        d = r.json(); sid = d["submission_id"]; qs = d["questions"]
        qmap = {q["type"]: q for q in qs}
        for rnd in range(args.rounds):
            q = qs[rnd % len(qs)]
            timed(rec, "POST /submissions/heartbeat", s.post, f"{B}/submissions/heartbeat", headers=h, timeout=120,
                  json={"submission_id": sid, "question_id": q["id"]})
            events = [{"question_id": q["id"], "event_type": "keystroke", "payload": {}} for _ in range(60)] + \
                     [{"question_id": q["id"], "event_type": "delete_burst", "payload": {}}]
            timed(rec, "POST /submissions/telemetry", s.post, f"{B}/submissions/telemetry", headers=h, timeout=120,
                  json={"submission_id": sid, "events": events})
            timed(rec, "POST /submissions/answer", s.post, f"{B}/submissions/answer", headers=h, timeout=120,
                  json={"question_id": qmap["mcq"]["id"], "selected_option_index": 1})
        timed(rec, "POST /submissions/answer", s.post, f"{B}/submissions/answer", headers=h, timeout=120,
              json={"question_id": qmap["subjective"]["id"], "answer_text": "A process owns its memory space, but threads inside one process share that memory."})
        timed(rec, "POST /submissions/answer", s.post, f"{B}/submissions/answer", headers=h, timeout=120,
              json={"question_id": qmap["coding"]["id"], "answer_text": f"print(int(input())*2)  # {i}", "language": "python"})
        timed(rec, "POST /submissions/finalize (graded)", s.post, f"{B}/submissions/finalize", headers=h, timeout=300,
              json={"submission_id": sid})

    print(f"Releasing {N} students simultaneously ...")
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=N) as pool:
        list(pool.map(student, range(N)))
    wall = time.perf_counter() - t0
    report(rec, wall, f"=== {N} students, all starting at the same instant ===")

    rec2 = Recorder()
    t0 = time.perf_counter()
    timed(rec2, "GET /live/{exam}", requests.get, f"{B}/live/{eid}", headers=teacher, timeout=300)
    timed(rec2, "GET roster", requests.get, f"{B}/analytics/exam/{eid}/roster", headers=teacher, timeout=300)
    timed(rec2, "GET collusion (O(n^2))", requests.get, f"{B}/review/collusion/{eid}", headers=teacher, timeout=600)
    timed(rec2, "GET review queue", requests.get, f"{B}/review/queue/{eid}", headers=teacher, timeout=300)
    report(rec2, time.perf_counter() - t0, f"=== teacher-side heavy endpoints with {N} submissions ===")

    roster = requests.get(f"{B}/analytics/exam/{eid}/roster", headers=teacher, timeout=300).json()
    graded = sum(1 for r in roster["rows"] if r["status"] == "submitted")
    print(f"\nIntegrity check: {graded}/{N} submissions graded and stored.")


if __name__ == "__main__":
    main()
