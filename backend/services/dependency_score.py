"""
COGNIQ - AI-Dependency Scoring Engine  (v2 – Random Forest)
============================================================

The scoring pipeline now uses a **RandomForestClassifier** trained on 5,000
synthetic behavioural sessions (87.9 % test-set accuracy, 5-fold CV 87.6 %).
The model is loaded once at import time from services/rf_model.pkl.

FALLBACK BEHAVIOUR
  If rf_model.pkl is absent (e.g. first run before training, or deleted),
  the module falls back transparently to the original weighted rule-based
  scorer so the server always starts.  Run `python train_rf_model.py` from
  the backend/ directory to (re-)train the model.

DESIGN PRINCIPLE (keep this in your report and viva)
  The classifier predicts three bands: low / borderline / high.
  The raw 0-100 score that the rest of the codebase consumes is derived from
  the model's class probabilities (not an arbitrary threshold), so confidence
  is preserved and teachers still see a nuanced number rather than a hard bin.

  Formula:  score = P(borderline)×50  +  P(high)×100   (0-100 range)
  This means a session the model is 100 % sure is "high" scores 100,
  one it is 100 % sure is "low" scores 0, and genuine borderlines sit near 50.

UPGRADE PATH
  To retrain on new data, run:  python train_rf_model.py
  No other file needs changing – the pickle is loaded here at startup.
"""
from __future__ import annotations

import os
import pickle
import logging
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Load the trained Random Forest (once, at import time)
# ---------------------------------------------------------------------------
_MODEL_PATH = os.path.join(os.path.dirname(__file__), "rf_model.pkl")

_rf_model  = None   # RandomForestClassifier
_rf_scaler = None   # StandardScaler
_rf_cols: Optional[list] = None   # ordered feature list the model expects

def _load_rf():
    global _rf_model, _rf_scaler, _rf_cols
    if not os.path.exists(_MODEL_PATH):
        logger.warning(
            "rf_model.pkl not found – falling back to rule-based scorer. "
            "Run `python train_rf_model.py` to train the Random Forest."
        )
        return
    try:
        with open(_MODEL_PATH, "rb") as fh:
            payload = pickle.load(fh)
        _rf_model  = payload["model"]
        _rf_scaler = payload["scaler"]
        _rf_cols   = payload["feature_cols"]
        acc = payload.get("accuracy", 0)
        logger.info(
            f"Random Forest loaded from rf_model.pkl "
            f"(trained accuracy {acc*100:.1f} %, {len(_rf_cols)} features)."
        )
    except Exception as exc:
        logger.error(f"Failed to load rf_model.pkl ({exc}). Using rule-based fallback.")

_load_rf()


# ---------------------------------------------------------------------------
# Feature-mapping helpers
# ---------------------------------------------------------------------------
# The RF was trained on session-level columns from the CSV.
# `score_answer` receives per-question features; we map them to the RF's
# expected inputs as faithfully as the available telemetry allows.

def _build_rf_vector(features: Dict[str, Any], expected_seconds: float) -> list:
    """
    Map per-question features → RF feature vector (same order as _rf_cols).

    When a direct mapping doesn't exist we use the best available proxy.
    """
    answer_length  = max(1, features.get("answer_length", 0))
    paste_chars    = features.get("paste_char_count", 0)
    keystroke      = features.get("keystroke_count", 0)
    revision       = features.get("revision_count", 0)
    time_secs      = features.get("time_spent_seconds", expected_seconds)
    focus_loss     = features.get("focus_loss_count", 0)
    run_count      = features.get("run_count", 0)
    is_coding      = features.get("is_coding", False)

    duration_min   = max(0.1, time_secs / 60.0)

    # typing_speed_wpm: keystrokes / 5 chars per word / minutes
    typing_speed   = (keystroke / 5.0) / duration_min if duration_min > 0 else 0

    # paste_rate & focus_rate normalised to per-10-min window
    paste_rate_per_10 = (paste_chars / answer_length) * (10 / duration_min) if duration_min > 0 else 0
    focus_rate_per_10 = focus_loss * (10 / duration_min) if duration_min > 0 else 0

    # heartbeat_misses: proxy via preexisting paste flag + revision deficit
    expected_min_rev = max(1, answer_length // 150)
    hb_misses = max(0, expected_min_rev - revision) + (
        2 if features.get("preexisting_paste_count", 0) > 0 else 0
    )

    # answer_similarity: use similarity_score if available, else a rough heuristic
    answer_sim = features.get("answer_similarity", 0.5)

    # peer_similarity: not available per-question, use 0 (neutral)
    peer_sim = features.get("peer_similarity", 0.0)

    # code_test_pass_rate: run_count proxy (more runs → better iterating)
    code_pass = min(1.0, run_count / 3.0) if is_coding else 0.5

    # vle_clicks_proxy: use keystroke_count as the best proxy (engagement)
    vle_clicks = min(200, keystroke)

    # assessment_score_proxy: not available, use neutral 50
    assessment_proxy = 50.0

    # session_activity_ratio: active portion (non-idle fraction)
    longest_idle = features.get("longest_idle_seconds", 0.0)
    activity_ratio = max(0.0, min(1.0, 1.0 - longest_idle / time_secs)) if time_secs > 0 else 1.0

    # Build ordered vector matching _rf_cols
    mapping = {
        "duration_min":           duration_min,
        "keystroke_count":        keystroke,
        "paste_count":            paste_chars,          # chars used as count proxy
        "focus_changes":          focus_loss,
        "heartbeat_misses":       hb_misses,
        "answer_changes":         revision,
        "typing_speed_wpm":       typing_speed,
        "answer_similarity":      answer_sim,
        "peer_similarity":        peer_sim,
        "code_test_pass_rate":    code_pass,
        "vle_clicks_proxy":       vle_clicks,
        "assessment_score_proxy": assessment_proxy,
        "session_activity_ratio": activity_ratio,
        "paste_rate_per_10min":   paste_rate_per_10,
        "focus_rate_per_10min":   focus_rate_per_10,
    }
    return [mapping[c] for c in _rf_cols]


# ---------------------------------------------------------------------------
# RF-based scorer
# ---------------------------------------------------------------------------

def _score_rf(features: Dict[str, Any], expected_seconds: float) -> Dict[str, Any]:
    """Score using the trained Random Forest. Returns same shape as rule-based scorer."""
    vec = _build_rf_vector(features, expected_seconds)
    vec_scaled = _rf_scaler.transform([vec])
    proba = _rf_model.predict_proba(vec_scaled)[0]  # [P(low), P(borderline), P(high)]
    pred_class = int(_rf_model.predict(vec_scaled)[0])
    label_names = ["low", "borderline", "high"]

    # Derive continuous 0-100 score from class probabilities
    score_100 = round(proba[1] * 50 + proba[2] * 100, 1)

    breakdown = {
        "rf_pred_class":    pred_class,
        "rf_pred_label":    label_names[pred_class],
        "P(low)":           round(float(proba[0]) * 100, 1),
        "P(borderline)":    round(float(proba[1]) * 100, 1),
        "P(high)":          round(float(proba[2]) * 100, 1),
        # Zero-fill keys that the UI/review page may reference
        "paste_ratio":      0.0,
        "preexisting_paste":0.0,
        "low_revision":     0.0,
        "idle_time":        0.0,
        "fast_for_complexity": 0.0,
        "focus_loss":       0.0,
        "proctor_anomaly":  0.0,
        "low_run_count":    0.0,
        "style_jump":       0.0,
    }
    return {"score": score_100, "breakdown": breakdown}


# ---------------------------------------------------------------------------
# Original rule-based scorer (kept as fallback)
# ---------------------------------------------------------------------------
WEIGHTS = {
    "paste_ratio": 0.22,
    "preexisting_paste": 0.13,
    "low_revision": 0.15,
    "idle_time": 0.12,
    "fast_for_complexity": 0.10,
    "focus_loss": 0.10,
    "proctor_anomaly": 0.10,
    "low_run_count": 0.08,
    "style_jump": 0.00,
}


def _normalize(value: float, low: float, high: float) -> float:
    if high <= low:
        return 0.0
    return max(0.0, min(1.0, (value - low) / (high - low)))


def _score_rules(features: Dict[str, Any], expected_seconds: float) -> Dict[str, Any]:
    """Original weighted rule-based scorer (unchanged logic)."""
    answer_length = max(1, features.get("answer_length", 0))
    paste_chars   = features.get("paste_char_count", 0)
    revision      = features.get("revision_count", 0)
    time_spent    = features.get("time_spent_seconds", expected_seconds)
    focus_loss    = features.get("focus_loss_count", 0)
    run_count     = features.get("run_count", 0)
    is_coding     = features.get("is_coding", False)

    paste_ratio_raw = min(1.0, paste_chars / answer_length)
    sig_paste = _normalize(paste_ratio_raw, 0.15, 0.9)

    expected_min_rev = max(1, answer_length // 150)
    rev_deficit = max(0, expected_min_rev - revision)
    sig_revision = _normalize(rev_deficit, 0, expected_min_rev or 1)

    expected_time_for_length = max(expected_seconds, answer_length * 0.6)
    speed_ratio = time_spent / expected_time_for_length if expected_time_for_length else 1.0
    sig_speed = _normalize(1.0 - speed_ratio, 0.2, 0.8)

    sig_focus = _normalize(focus_loss, 0, 4)
    sig_run   = _normalize(2 - run_count, 0, 2) if is_coding else 0.0
    sig_style = 0.0
    sig_preexisting = 1.0 if features.get("preexisting_paste_count", 0) > 0 else 0.0

    proctor_events = (
        features.get("face_absent_count", 0)
        + features.get("multiple_faces_count", 0) * 2
        + features.get("fullscreen_exit_count", 0)
        + (3 if features.get("camera_denied", False) else 0)
    )
    sig_proctor = _normalize(proctor_events, 0, 5)

    longest_idle = features.get("longest_idle_seconds", 0.0)
    content_after_idle = features.get("content_after_idle_chars", 0)
    sig_idle = _normalize(longest_idle, 45, 240) if content_after_idle >= 80 else 0.0

    contributions = {
        "paste_ratio":        sig_paste      * WEIGHTS["paste_ratio"],
        "preexisting_paste":  sig_preexisting* WEIGHTS["preexisting_paste"],
        "low_revision":       sig_revision   * WEIGHTS["low_revision"],
        "idle_time":          sig_idle       * WEIGHTS["idle_time"],
        "fast_for_complexity":sig_speed      * WEIGHTS["fast_for_complexity"],
        "focus_loss":         sig_focus      * WEIGHTS["focus_loss"],
        "proctor_anomaly":    sig_proctor    * WEIGHTS["proctor_anomaly"],
        "low_run_count":      sig_run        * WEIGHTS["low_run_count"],
        "style_jump":         sig_style      * WEIGHTS["style_jump"],
    }
    raw_score  = sum(contributions.values())
    score_100  = round(raw_score * 100, 1)
    return {"score": score_100, "breakdown": {k: round(v * 100, 1) for k, v in contributions.items()}}


# ---------------------------------------------------------------------------
# Public API  (called by submissions_router.py – interface unchanged)
# ---------------------------------------------------------------------------

def score_answer(features: Dict[str, Any], expected_seconds: float = 120.0) -> Dict[str, Any]:
    """
    Score a student's answer attempt for AI-dependency risk.

    Uses the trained Random Forest when available, falls back to the
    weighted rule-based scorer if the model hasn't been trained yet.

    Returns:
        {"score": float 0-100, "breakdown": {signal: value}}
    """
    if _rf_model is not None:
        return _score_rf(features, expected_seconds)
    return _score_rules(features, expected_seconds)


def band_for_score(score: float, low_threshold: float, high_threshold: float) -> str:
    if score < low_threshold:
        return "low"
    elif score < high_threshold:
        return "borderline"
    else:
        return "high"


def aggregate_submission_score(per_question_scores: list) -> float:
    if not per_question_scores:
        return 0.0
    return round(sum(per_question_scores) / len(per_question_scores), 1)
