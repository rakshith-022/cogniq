"""
COGNIQ – Random Forest Classifier Training Script
==================================================
Trains a RandomForestClassifier on the synthetic behavioural dataset and
saves the fitted model + feature-scaler to:
    backend/services/rf_model.pkl

Run once (from the backend/ directory):
    python train_rf_model.py

The saved model is loaded automatically by services/dependency_score.py
at startup. If the file is absent the system falls back to the original
rule-based scorer, so deleting rf_model.pkl reverts to the old behaviour.

Target variable : dependency_label  (low=0, borderline=1, high=2)
Features used   : the 15 numeric columns that the live telemetry pipeline
                  can compute at submission-finalization time.  Column names
                  are stored inside the pickle so the loader can verify them.
"""

import os
import pickle
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split, cross_val_score
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import classification_report, confusion_matrix, accuracy_score

# ── Paths ────────────────────────────────────────────────────────────────────
HERE   = os.path.dirname(os.path.abspath(__file__))
CSV    = os.path.join(HERE, "..", "..", "..", "..", ".gemini", "antigravity",
                      "brain", "75570000-b371-4ea1-8090-fe5ce8a7432d",
                      ".user_uploaded", "media_1794628715948_a629befe.csv")
# Fallback: look in the same directory
if not os.path.exists(CSV):
    CSV = os.path.join(HERE, "cogniq_synthetic_training_dataset.csv")

OUT_PKL = os.path.join(HERE, "services", "rf_model.pkl")

# ── Feature columns (must match what dependency_score.py sends to predict) ──
FEATURE_COLS = [
    "duration_min",           # total session duration
    "keystroke_count",        # raw keystrokes
    "paste_count",            # number of paste events
    "focus_changes",          # tab / window switches
    "heartbeat_misses",       # missed heartbeats (connectivity proxy)
    "answer_changes",         # answer field edits
    "typing_speed_wpm",       # characters / time → wpm
    "answer_similarity",      # semantic similarity to reference answers
    "peer_similarity",        # cosine sim vs other students in the group
    "code_test_pass_rate",    # fraction of hidden tests passed
    "vle_clicks_proxy",       # VLE / LMS activity proxy
    "assessment_score_proxy", # expected score from past performance
    "session_activity_ratio", # active / total time ratio
    "paste_rate_per_10min",   # pastes normalised by duration
    "focus_rate_per_10min",   # focus-changes normalised by duration
]

LABEL_COL = "label_code"   # 0=low, 1=borderline, 2=high
LABEL_NAMES = ["low", "borderline", "high"]


def load_data(csv_path: str) -> tuple:
    df = pd.read_csv(csv_path)
    print(f"Loaded {len(df):,} rows from: {os.path.basename(csv_path)}")
    print(f"Label distribution:\n{df['dependency_label'].value_counts()}\n")

    missing = [c for c in FEATURE_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"CSV is missing columns: {missing}")

    X = df[FEATURE_COLS].fillna(0).values
    y = df[LABEL_COL].values
    return X, y


def train(X, y):
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.20, random_state=42, stratify=y
    )

    scaler = StandardScaler()
    X_train_s = scaler.fit_transform(X_train)
    X_test_s  = scaler.transform(X_test)

    clf = RandomForestClassifier(
        n_estimators=300,
        max_depth=None,
        min_samples_split=4,
        min_samples_leaf=2,
        max_features="sqrt",
        class_weight="balanced",
        random_state=42,
        n_jobs=-1,
    )
    clf.fit(X_train_s, y_train)

    # ── Evaluation ──────────────────────────────────────────────────────────
    y_pred = clf.predict(X_test_s)
    acc = accuracy_score(y_test, y_pred)
    print("=" * 60)
    print(f"Test-set accuracy : {acc*100:.2f}%")
    print("\nClassification report:")
    print(classification_report(y_test, y_pred, target_names=LABEL_NAMES))
    print("Confusion matrix (rows=actual, cols=predicted):")
    print(pd.DataFrame(
        confusion_matrix(y_test, y_pred),
        index=[f"actual_{l}" for l in LABEL_NAMES],
        columns=[f"pred_{l}" for l in LABEL_NAMES],
    ).to_string())

    cv_scores = cross_val_score(clf, scaler.transform(X), y, cv=5, scoring="accuracy", n_jobs=-1)
    print(f"\n5-fold CV accuracy : {cv_scores.mean()*100:.2f}% ± {cv_scores.std()*100:.2f}%")

    # ── Feature importances ─────────────────────────────────────────────────
    importances = sorted(zip(FEATURE_COLS, clf.feature_importances_), key=lambda x: -x[1])
    print("\nFeature importances (top 10):")
    for feat, imp in importances[:10]:
        bar = "█" * int(imp * 50)
        print(f"  {feat:<30}  {imp:.4f}  {bar}")

    print("=" * 60)
    return clf, scaler, acc


def save_model(clf, scaler, acc):
    payload = {
        "model":        clf,
        "scaler":       scaler,
        "feature_cols": FEATURE_COLS,
        "label_names":  LABEL_NAMES,
        "accuracy":     acc,
    }
    os.makedirs(os.path.dirname(OUT_PKL), exist_ok=True)
    with open(OUT_PKL, "wb") as f:
        pickle.dump(payload, f)
    print(f"\n✅  Model saved → {OUT_PKL}")


if __name__ == "__main__":
    X, y = load_data(CSV)
    clf, scaler, acc = train(X, y)
    save_model(clf, scaler, acc)
    print("\nDone. Restart the COGNIQ server to load the new model.")
