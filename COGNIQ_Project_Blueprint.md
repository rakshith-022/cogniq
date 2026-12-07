# COGNIQ — AI-Usage-Aware Online Examination Platform
### Final Year Engineering Project Blueprint

---

## 1. One-Line Pitch (for your guide/interviewer)

> "COGNIQ is an online exam platform that doesn't just grade *what* a student answered — it analyzes *how* they arrived at the answer, using behavioral, code-editing, and semantic signals to flag likely AI-assisted or copied work, while giving teachers final human judgment on borderline cases."

This sentence alone answers "what's the use?" — lead with it whenever asked.

---

## 2. Problem Statement

Online exams removed physical invigilation, and generative AI (ChatGPT, Copilot, etc.) has made it trivial for students to get correct-looking answers without understanding. Existing platforms (Google Forms, Moodle quizzes, HackerRank-style testers) check **correctness**, not **authenticity of effort**. COGNIQ closes that gap by treating the exam as a *process to analyze*, not just an *output to grade*.

---

## 3. System Actors

| Actor | Capabilities |
|---|---|
| **Admin** | Manage institutions, teachers, students, global thresholds |
| **Teacher** | Create/schedule exams, author questions (MCQ, subjective, coding), view live monitoring, review borderline cases, override AI-verdict, view analytics |
| **Student** | Take exam, write code in built-in compiler, write subjective answers, view own "AI-dependency dashboard" after results are released |

---

## 4. High-Level Architecture

```
┌─────────────────────┐        ┌──────────────────────┐
│   Frontend (React)  │◄──────►│   API Gateway (Node/  │
│  Student + Teacher   │        │   Express or FastAPI) │
│      Portals         │        └──────────┬────────────┘
└─────────────────────┘                    │
        │  WebSocket (live events)         │
        ▼                                  ▼
┌─────────────────────┐        ┌──────────────────────┐
│ Event Capture Layer  │        │   Core Services       │
│ (keystrokes, clip-   │        │ - Exam Engine         │
│ board, focus, video) │        │ - Auth (JWT/OAuth)    │
└──────────┬───────────┘        │ - Compiler Service     │
           │                    │ - Semantic Eval Service│
           ▼                    │ - AI-Detection Engine  │
┌─────────────────────┐        └──────────┬────────────┘
│  Message Queue        │                   │
│  (Kafka/RabbitMQ)     │◄──────────────────┘
└──────────┬───────────┘
           ▼
┌─────────────────────┐        ┌──────────────────────┐
│  Feature Extraction   │──────►│  ML Scoring Model      │
│  Pipeline              │       │  (Dependency Score)    │
└──────────┬───────────┘        └──────────┬────────────┘
           ▼                                ▼
┌─────────────────────┐        ┌──────────────────────┐
│   PostgreSQL           │        │  Analytics/Dashboard   │
│  (users, exams,        │        │  Service (aggregates,  │
│   answers, verdicts)   │        │  charts, reports)      │
└─────────────────────┘        └──────────────────────┘
```

**Suggested stack:**
- Frontend: React + TypeScript, Monaco Editor (VS Code's editor, for the code environment), Chart.js/Recharts for dashboards
- Backend: Node.js (Express/NestJS) or Python (FastAPI) — FastAPI is easier to pair with the ML pieces
- Compiler sandboxing: Judge0 (open-source, self-hostable) or Docker-based isolated containers per language
- Database: PostgreSQL (structured exam/user data) + MongoDB or TimescaleDB (high-frequency event/telemetry data)
- Real-time: WebSockets (Socket.IO) for live proctoring events
- ML/NLP: Python microservice using `sentence-transformers` for semantic matching, `scikit-learn`/`XGBoost` for the dependency classifier
- Queue: Redis Streams (simpler than Kafka for a student project) for buffering keystroke/event data before feature extraction

---

## 5. Feature Set (Box by Box)

### 5.1 Teacher Portal
- Create exam: set duration, question bank (MCQ / subjective / coding), negative marking, randomized question order
- Schedule exam: start/end window, per-student or per-batch access
- Live monitoring dashboard: see who's online, current question, flag count in real time
- Post-exam review queue: sorted by "dependency score," borderline cases surfaced first
- Manual override: teacher can accept/reject the AI verdict, with a mandatory comment field (creates an audit trail — important, see Section 8)
- Analytics: class-wide distribution of scores vs dependency, per-question difficulty vs AI-flag correlation

### 5.2 Student Portal
- Exam-taking interface with timer, question navigation, auto-save
- Built-in multi-language code compiler/IDE (Monaco editor + Judge0 execution)
- Post-result **"Self-Insight Dashboard"**: shows the student their own revision pattern, time-per-question, and dependency score *with an explanation of which signals contributed* — this is a strong differentiator, frame it as a **formative/learning tool**, not just surveillance
- Practice mode: same detection running but purely for self-awareness, no grading impact — good "safe" feature to demo

### 5.3 Question & Answer Engine
- MCQ: standard
- Subjective (short/long answer): **semantic similarity matching** instead of exact string match
  - Use sentence embeddings (`all-MiniLM-L6-v2` or similar lightweight model) to embed both the model answer and student answer, compute cosine similarity, and mark full/partial/no credit based on a tunable threshold
  - Store multiple acceptable "reference answers" per question to widen coverage
- Coding questions: compiled/executed against hidden test cases (Judge0), **plus** code-authorship analysis (see 5.4)

### 5.4 AI-Usage / Authenticity Detection Engine (the core novelty)

Break this into signal categories — this structure alone will impress an interviewer because it shows you didn't treat "AI detection" as one magic black box.

**A. Behavioral / Typing Signals**
- Keystroke dynamics: typing speed, inter-key latency, burst patterns
- Revision pattern: number of edits, deletions, backspacing — genuine problem-solving usually shows iterative small edits; AI-paste shows one large insertion with few subsequent edits
- Pause-before-answer time vs question complexity (very short pause on a hard question is suspicious)
- Idle time followed by a sudden large text block

**B. Paste / Clipboard Signals**
- Clipboard access API (with consent) to detect paste events, paste size, and paste frequency
- Compare pasted content length vs total answer length (a 400-character paste that becomes the entire answer is a strong signal)
- Cross-reference paste content against known AI-output stylistic markers (see D)

**C. Code-specific Signals (for coding questions)**
- Keystroke-level code diff replay: reconstruct the "edit timeline" of the code, not just the final submission
- Compilation/run frequency: students debugging their own code typically compile many times with small changes; a single paste-then-pass pattern is a flag
- Code style consistency check across the exam (sudden shift in variable naming convention, indentation style, or commenting style mid-exam)

**D. Content / Linguistic Signals**
- Stylometric analysis of subjective answers: sentence burstiness/perplexity-style heuristics (AI text tends to have more uniform sentence length and lower "burstiness" than human writing) — you can approximate this without needing a proprietary AI-detector API, using open-source burstiness/perplexity scoring, and should openly describe it as a *heuristic signal*, not a certainty
- Vocabulary-level jump detection: sudden appearance of unusually advanced vocabulary/terminology inconsistent with the student's earlier answers in the same exam

**E. Environmental / Proctoring Signals**
- Webcam: periodic snapshot or continuous feed with face-presence and multiple-face detection (OpenCV/MediaPipe), gaze-away frequency
- Tab/window focus-loss detection (`visibilitychange` and `blur` events) — count and duration of focus loss
- Full-screen enforcement with exit-attempt logging

**F. Composite Dependency Score**
- Feed all the above as features into a lightweight classifier (Logistic Regression or Random Forest works well for a final-year project — explainable, and you can show feature importance, which is a great viva talking point)
- Output: a 0–100 "AI Dependency Score" per student per exam, plus a per-question breakdown
- Score bands:
  - **Low (0–30):** clean, no action
  - **Borderline (30–70):** routed to teacher review queue with evidence bundle (replay + flagged events)
  - **High (70–100):** flagged prominently, still requires teacher confirmation before any penalty (never auto-penalize — see Ethics section)

### 5.5 Analytics Dashboard
- Teacher: class heatmap of dependency scores, per-question flag rate, trend over multiple exams for the same student (repeated borderline cases matter more than one-off)
- Student: personal trend across exams, "your revision pattern vs class average," explainability panel

---

## 6. Worst-Case Scenarios & How You Mitigate Them

An interviewer will specifically probe this — showing you've thought about failure modes is worth more than the feature list itself.

| Scenario | Risk | Mitigation |
|---|---|---|
| **False positive** — a genuinely fast, confident student gets flagged | Unfair penalty, reputational harm | Never auto-fail; always route to human teacher review with full evidence; state explicitly that the system produces a *risk score*, not a verdict |
| **False negative** — student uses AI on a second device (phone) out of camera view | Detection misses it entirely | Acknowledge as a known limitation; mitigate partially via strict full-screen/tab-switch policies and randomized/time-boxed questions per student to reduce copy-value; be honest in your report that 100% proctoring is not achievable |
| **Clipboard/keystroke APIs blocked or spoofed** by a technically savvy student (browser extensions, automation scripts) | Signal loss or corrupted data | Server-side sanity checks (e.g., total keystroke count vs final text length should roughly correlate); flag statistically impossible patterns (e.g., zero keystroke events but full answer present) as a distinct anomaly category |
| **Privacy/legal pushback** — webcam + clipboard monitoring feels invasive | Ethical/legal risk, student trust | Explicit informed consent screen before exam start, data retention policy (auto-delete raw video after review window), anonymized aggregate analytics, comply conceptually with data-protection principles (mention GDPR/India's DPDP Act in your report) |
| **Bias in the ML model** — flags certain typing styles/disabilities unfairly (e.g., students using assistive tech type differently) | Discrimination risk | Allow teachers to whitelist/exempt students with documented accommodations; keep the model interpretable so bias can be audited via feature importance |
| **Scale** — many students taking exam simultaneously, webcam/keystroke streams overloading backend | System crash during high-stakes exam | Use event batching (send telemetry every N seconds, not per-keystroke), queue-based async processing, horizontal scaling notes even if you don't actually deploy at scale |
| **Network drop mid-exam** | Student loses answers/time | Auto-save every N seconds to local storage + server sync on reconnect; grace-period re-entry |
| **Teacher bias in manual override** | Inconsistent final decisions | Require a mandatory justification comment on every override, logged and visible in audit trail, for accountability |
| **Semantic matcher over/under-crediting** | Wrong grades on subjective answers | Tunable threshold per question, teacher can manually re-grade any auto-graded subjective answer |
| **Judge0/compiler sandbox escape or resource abuse** | Security risk, server compromise | Explicitly containerize with strict CPU/memory/time limits and no network access inside the execution sandbox |

---

## 7. Feasibility Scoping (MVP vs Stretch)

Be honest with your guide about what's realistic in a final-year timeline. Propose it in tiers:

**MVP (must-have, demoable):**
- Teacher creates exam, student takes it (MCQ + one coding question type via Judge0)
- Clipboard paste detection + keystroke revision-count tracking
- Semantic matching for subjective answers
- Basic composite dependency score (rule-based weighted sum is fine — you don't *need* a trained ML model to start)
- Teacher review queue with override
- Basic dashboards

**Stretch (if time permits):**
- Trained ML classifier (Random Forest) instead of rule-based scoring, trained on synthetic/self-generated labeled data (you can simulate "AI-assisted" vs "genuine" sessions yourself for training data — explain this honestly in your report, since you won't have real exam misconduct data)
- Webcam-based gaze/face-count detection
- Stylometric/burstiness analysis of subjective text
- Full audit-trail/replay UI (visually replaying a student's typing timeline is a great demo feature)

Say this plainly if asked: *"For a working prototype we implemented X live; Y is designed and partially simulated due to data/time constraints, and Z is documented as future work."* This is a completely normal and respected way to scope a final-year project — nobody expects a production SaaS.

---

## 8. Ethics & Responsible-Use Framing (important — have this ready)

State these principles explicitly in your report/demo, they preempt the toughest questions:
1. **The system never auto-penalizes.** It only assists human judgment — final decision always rests with the teacher.
2. **Explainability over black-box scoring** — every flag shows *why* (which signals fired), not just a number.
3. **Informed consent** for camera/clipboard access, with a clear policy shown before exam start.
4. **Data minimization** — retain raw proctoring data only as long as needed for review, then purge/anonymize.
5. **No signal is treated as proof** — even a "high" AI-dependency score is described as a *risk indicator requiring review*, never as "cheating detected."

---

## 9. Likely Guide/Interviewer Questions — Prepared Answers

**Q: How is this different from existing proctoring tools (like Proctorio, Mettl)?**
A: Most tools focus on *preventing* cheating via lockdown/webcam alone. COGNIQ focuses on *analyzing the process of answering* — revision patterns, code-editing behavior, semantic understanding — to distinguish AI-dependence from genuine effort, and gives the *student* their own dashboard, turning it into a self-awareness/learning tool, not just surveillance.

**Q: How do you avoid false accusations?**
A: The system never gives a final verdict — it produces a risk score with full evidence, and a human teacher makes the call. Borderline cases are explicitly routed for review rather than auto-penalized.

**Q: Can't a smart student bypass keystroke tracking?**
A: Partially — no system is 100% foolproof (I state this openly). But bypass attempts themselves create detectable anomalies (e.g., final text appearing with near-zero keystroke events), which are treated as a distinct suspicious category rather than being missed entirely.

**Q: Why semantic matching instead of exact-match grading?**
A: Subjective/conceptual answers can be phrased many valid ways. Exact-match unfairly penalizes correct understanding phrased differently. Embedding-based cosine similarity against multiple reference answers grades meaning, not wording.

**Q: What's your dataset for training the ML model?**
A: Real labeled cheating data doesn't exist for an academic project — I generated a synthetic/simulated dataset by having volunteers complete tasks both independently and with AI assistance, logging the same telemetry, to train and validate the classifier. (Prepare this as an actual mini-experiment if you can — it's a strong, honest answer.)

**Q: What's the real-world business/institutional value?**
A: Universities and certification bodies (like NPTEL, Coursera-style MOOCs) increasingly need to verify genuine skill in remote assessments as AI tools become ubiquitous — this addresses a real, current, and growing institutional pain point.

---

## 10. Suggested Project Report Structure

1. Abstract
2. Problem statement & motivation (AI in education, integrity concerns)
3. Literature survey (existing proctoring tools, plagiarism detectors, AI-text detectors — cite their limitations)
4. System requirements (functional/non-functional)
5. System design (architecture diagram above, ER diagram, sequence diagrams for exam flow and detection pipeline)
6. Implementation details per module
7. AI-detection methodology (this is your unique contribution — give it the most depth)
8. Results/evaluation (even small-scale: precision/recall of your classifier on your simulated dataset, semantic matching accuracy vs exact-match baseline)
9. Ethical considerations
10. Limitations & future work
11. Conclusion

---

## 11. Name Justification (small nice-to-have for your presentation)
**COGNIQ** = **Cogn**ition + **IQ** — reflects that the platform measures cognitive process and genuine understanding, not just output correctness. Simple line to include on your title slide.
