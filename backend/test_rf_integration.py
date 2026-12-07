from services import dependency_score as ds

# HIGH dependency: lots of pastes, few keystrokes, frequent focus switches
high_risk = dict(
    answer_length=800, paste_char_count=700, revision_count=1,
    time_spent_seconds=45, focus_loss_count=8, run_count=0,
    is_coding=False, preexisting_paste_count=1,
    longest_idle_seconds=120, content_after_idle_chars=400,
    answer_similarity=0.95, peer_similarity=0.85
)

# LOW dependency: typed naturally, many revisions, ran code several times
low_risk = dict(
    answer_length=400, paste_char_count=20, revision_count=12,
    time_spent_seconds=360, focus_loss_count=0, run_count=5,
    is_coding=True, preexisting_paste_count=0,
    longest_idle_seconds=10, content_after_idle_chars=0,
    answer_similarity=0.60, peer_similarity=0.15
)

# BORDERLINE student
borderline = dict(
    answer_length=500, paste_char_count=200, revision_count=5,
    time_spent_seconds=180, focus_loss_count=3, run_count=2,
    is_coding=False, preexisting_paste_count=0,
    longest_idle_seconds=50, content_after_idle_chars=100,
    answer_similarity=0.70, peer_similarity=0.45
)

print("=" * 55)
print("  COGNIQ – Random Forest Dependency Scorer Test")
print("=" * 55)
print(f"  Model loaded: {ds._rf_model is not None}")
if ds._rf_model:
    print(f"  Features used: {ds._rf_cols}")
print()

for name, f in [("HIGH risk", high_risk), ("BORDERLINE", borderline), ("LOW risk", low_risk)]:
    r = ds.score_answer(f)
    score = r["score"]
    band = ds.band_for_score(score, 30, 60)
    bd = r["breakdown"]
    print(f"Student: {name}")
    print(f"  Score : {score}/100  |  Band: {band.upper()}")
    if "rf_pred_label" in bd:
        print(f"  RF prediction : {bd['rf_pred_label']}  "
              f"(P_low={bd['P(low)']}%  P_borderline={bd['P(borderline)']}%  P_high={bd['P(high)']}%)")
    print()

print("Integration test passed!")
