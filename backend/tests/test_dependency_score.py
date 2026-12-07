"""
Dependency scoring: the core signal-to-score pipeline, tested at the unit
level (services.dependency_score) rather than through the API, since these
are pure functions - no database or HTTP needed to verify the scoring logic
itself behaves correctly on known inputs.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import dependency_score as ds


def _genuine_features(answer_length=400):
    """What a student who actually typed the answer looks like."""
    return {
        "answer_length": answer_length,
        "paste_char_count": 0,
        "revision_count": 6,
        "time_spent_seconds": answer_length * 0.7,
        "focus_loss_count": 0,
        "run_count": 4,
        "is_coding": False,
        "preexisting_paste_count": 0,
        "face_absent_count": 0,
        "multiple_faces_count": 0,
        "fullscreen_exit_count": 0,
        "camera_denied": False,
        "longest_idle_seconds": 5,
        "content_after_idle_chars": 0,
    }


def _suspicious_features(answer_length=400):
    """What a paste-and-submit attempt looks like."""
    return {
        "answer_length": answer_length,
        "paste_char_count": answer_length,
        "revision_count": 0,
        "time_spent_seconds": 8,
        "focus_loss_count": 3,
        "run_count": 0,
        "is_coding": False,
        "preexisting_paste_count": 1,
        "face_absent_count": 2,
        "multiple_faces_count": 1,
        "fullscreen_exit_count": 2,
        "camera_denied": False,
        "longest_idle_seconds": 120,
        "content_after_idle_chars": answer_length,
    }


def test_genuine_behavior_scores_low():
    result = ds.score_answer(_genuine_features())
    assert result["score"] < 30


def test_suspicious_behavior_scores_high():
    result = ds.score_answer(_suspicious_features())
    assert result["score"] > 50


def test_suspicious_scores_higher_than_genuine():
    genuine = ds.score_answer(_genuine_features())["score"]
    suspicious = ds.score_answer(_suspicious_features())["score"]
    assert suspicious > genuine


def test_score_bounded_0_to_100():
    for features in (_genuine_features(), _suspicious_features()):
        result = ds.score_answer(features)
        assert 0 <= result["score"] <= 100


def test_breakdown_signals_sum_to_score():
    result = ds.score_answer(_suspicious_features())
    total = sum(result["breakdown"].values())
    assert abs(total - result["score"]) < 0.5  # rounding tolerance


def test_band_thresholds():
    assert ds.band_for_score(10, 30, 70) == "low"
    assert ds.band_for_score(50, 30, 70) == "borderline"
    assert ds.band_for_score(90, 30, 70) == "high"
    # boundary values
    assert ds.band_for_score(30, 30, 70) == "borderline"  # low end is exclusive
    assert ds.band_for_score(70, 30, 70) == "high"


def test_idle_gap_alone_does_not_trigger_flag():
    """A long pause with nothing typed right after it is thinking, not cheating - must not be scored."""
    features = _genuine_features()
    features["longest_idle_seconds"] = 180
    features["content_after_idle_chars"] = 0  # nothing appeared after the gap
    result = ds.score_answer(features)
    assert result["breakdown"]["idle_time"] == 0


def test_idle_gap_followed_by_content_does_trigger_flag():
    features = _genuine_features()
    features["longest_idle_seconds"] = 180
    features["content_after_idle_chars"] = 300  # a big chunk appeared right after
    result = ds.score_answer(features)
    assert result["breakdown"]["idle_time"] > 0
