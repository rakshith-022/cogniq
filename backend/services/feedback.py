"""
COGNIQ - Student Feedback Generator

Turns a dependency-score breakdown into plain-language, non-accusatory
guidance for the student's own dashboard.

TONE IS A DESIGN DECISION, not decoration - worth defending if asked:
    Every message is phrased as an observation plus a study suggestion, never
    as an accusation. The system cannot know whether a student used AI; it
    only knows what their editing behaviour looked like. Wording like "you
    cheated" would assert something the data does not support, and would make
    the student dashboard a punishment surface rather than a learning one.

    The teacher's review screen is where a judgement gets made, by a human.
    This screen is where the student gets something useful out of the same
    data. Keeping those two purposes separate is the point.
"""
from typing import Dict, List


# Threshold above which a signal is considered notable enough to mention.
SIGNAL_MENTION_THRESHOLD = 8.0

SIGNAL_FEEDBACK = {
    "paste_ratio": {
        "observation": "Most of your answer arrived as pasted text rather than being typed out.",
        "suggestion": "Try drafting directly in the answer box, even roughly. Writing an idea in your own "
                      "words is what makes it stick, and it's what an examiner is really testing.",
    },
    "preexisting_paste": {
        "observation": "Some pasted content was already on your clipboard before the exam started.",
        "suggestion": "Clear your clipboard before an exam begins. Arriving with prepared text on it looks "
                       "the same to the system as bringing in outside material, even when that wasn't your intent.",
    },
    "low_revision": {
        "observation": "Your answers appeared largely complete on first entry, with few edits afterwards.",
        "suggestion": "Working through a problem usually leaves a trail: false starts, rewrites, corrections. "
                       "If you're arriving at finished answers without that, check whether you could reproduce "
                       "the reasoning from scratch.",
    },
    "fast_for_complexity": {
        "observation": "You completed some answers considerably faster than their length would normally take to compose.",
        "suggestion": "Speed isn't a problem in itself. But if you finished well ahead of the time the material "
                       "needs, use the leftover time to check whether you could explain each answer aloud.",
    },
    "focus_loss": {
        "observation": "You switched away from the exam window several times.",
        "suggestion": "Close other tabs and applications before starting. Even innocent switching gets logged and "
                       "can make an otherwise clean submission look ambiguous.",
    },
    "proctor_anomaly": {
        "observation": "The camera check recorded some anomalies, such as your face not being visible, another "
                       "person in frame, or leaving fullscreen.",
        "suggestion": "Sit facing the camera in a room on your own, and stay in fullscreen for the whole exam. "
                       "If something unavoidable comes up, tell your teacher afterwards so it can be noted.",
    },
    "low_run_count": {
        "observation": "Your code passed its tests with very little iteration - few runs before a working answer.",
        "suggestion": "Run your code early and often, even when you're confident. Debugging is a graded skill in "
                       "most programming courses, and the iteration is evidence you did the work.",
    },
    "idle_time": {
        "observation": "There were long gaps of inactivity followed by large blocks of text appearing.",
        "suggestion": "If you're stuck, write down your partial thinking rather than leaving the box empty. "
                       "Partial reasoning earns partial credit; a gap followed by a perfect answer earns scrutiny.",
    },
}

BAND_SUMMARY = {
    "low": {
        "headline": "Your work pattern looks independent.",
        "body": "Your editing behaviour across this exam is consistent with working through the problems "
                "yourself. Nothing here needs your attention.",
    },
    "borderline": {
        "headline": "Some patterns here are worth a look.",
        "body": "A few signals in this attempt are the kind that get a submission sent for teacher review. "
                "That is not an accusation - there are ordinary explanations for all of them - but the notes "
                "below are worth reading, both for your own study habits and to avoid ambiguity next time.",
    },
    "high": {
        "headline": "This attempt has been flagged for review.",
        "body": "Several signals in this attempt suggest the answers may not have been composed during the exam. "
                "Your teacher will review it and make the final decision - the system does not decide this on its "
                "own. If there's context they should know, speak to them directly.",
    },
}


def generate_feedback(dependency_score: float, band: str,
                       per_question: List[Dict]) -> Dict:
    """
    Returns:
      {
        "headline": str,
        "body": str,
        "points": [{"signal": str, "observation": str, "suggestion": str, "strength": float}],
        "strengths": [str],
      }
    """
    band = band or "low"
    summary = BAND_SUMMARY.get(band, BAND_SUMMARY["low"])

    # Aggregate each signal's contribution across all questions, so we comment
    # on patterns rather than one-off blips.
    totals: Dict[str, float] = {}
    counts: Dict[str, int] = {}
    for q in per_question or []:
        for signal, value in (q.get("dependency_breakdown") or {}).items():
            if value and value > 0:
                totals[signal] = totals.get(signal, 0.0) + value
                counts[signal] = counts.get(signal, 0) + 1

    n_questions = max(1, len(per_question or []))
    points = []
    for signal, total in sorted(totals.items(), key=lambda kv: kv[1], reverse=True):
        avg = total / n_questions
        if avg < SIGNAL_MENTION_THRESHOLD:
            continue
        fb = SIGNAL_FEEDBACK.get(signal)
        if not fb:
            continue
        points.append({
            "signal": signal,
            "observation": fb["observation"],
            "suggestion": fb["suggestion"],
            "strength": round(avg, 1),
            "questions_affected": counts.get(signal, 0),
        })

    # Say what went well too - a dashboard that only ever lists faults gets
    # ignored, and there's usually something genuine to point at.
    strengths = []
    all_signals = set(SIGNAL_FEEDBACK.keys())
    quiet = all_signals - set(totals.keys())
    if "paste_ratio" in quiet:
        strengths.append("You typed your answers out rather than pasting them.")
    if "low_revision" in quiet:
        strengths.append("Your answers show a clear editing trail - drafting, revising, correcting.")
    if "low_run_count" in quiet:
        strengths.append("You iterated on your code rather than submitting a first guess.")
    if "focus_loss" in quiet and "proctor_anomaly" in quiet:
        strengths.append("You stayed in the exam window throughout, with a clean camera record.")

    return {
        "headline": summary["headline"],
        "body": summary["body"],
        "points": points,
        "strengths": strengths,
    }
