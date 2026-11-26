"""
ML Phase 4 - train and compare 3 classifiers on the labeled data.

Models (as listed in README.md): Decision Tree, Random Forest,
Logistic Regression. The dataset is small (~150 company-years), so this
uses a stratified train/test split plus stratified 5-fold cross-validation
on the training set, instead of relying on a single split.

Outputs:
  models/decision_tree.joblib, random_forest.joblib, logistic_regression.joblib
  reports/results/model_comparison.csv

Run:  .venv\\Scripts\\python.exe src\\model_training.py
"""

import joblib
import pandas as pd
from pathlib import Path

from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import LabelEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier
from sklearn.metrics import accuracy_score, classification_report

BASE_DIR = Path(__file__).resolve().parent.parent
LABELED_FILE = BASE_DIR / "data" / "processed" / "ml" / "labeled_data.csv"
MODELS_DIR = BASE_DIR / "models"
RESULTS_DIR = BASE_DIR / "reports" / "results"

FEATURE_COLS = [
    "net_profit_margin", "asset_turnover", "cash_flow_to_revenue",
    "roe_pct", "debt_to_assets", "revenue_growth_yoy", "pat_growth_yoy",
]
LABEL_COL = "fundamental_tier"
RANDOM_STATE = 42


def load_xy():
    df = pd.read_csv(LABELED_FILE)
    X = df[FEATURE_COLS].copy()
    y_text = df[LABEL_COL].copy()
    encoder = LabelEncoder().fit(y_text)
    y = encoder.transform(y_text)
    return X, y, encoder


def build_models():
    # Decision Tree and Random Forest don't need scaled inputs; Logistic
    # Regression does, so it gets a scaler in front of it.
    return {
        "Decision Tree": DecisionTreeClassifier(max_depth=4, random_state=RANDOM_STATE),
        "Random Forest": RandomForestClassifier(n_estimators=200, max_depth=6, random_state=RANDOM_STATE),
        "Logistic Regression": Pipeline([
            ("scale", StandardScaler()),
            ("clf", LogisticRegression(max_iter=1000)),
        ]),
    }


def main():
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    X, y, encoder = load_xy()
    print("Rows:", len(X), "| features:", FEATURE_COLS)
    print("Classes:", list(encoder.classes_))

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.25, random_state=RANDOM_STATE, stratify=y
    )
    print(f"\nTrain rows: {len(X_train)}  Test rows: {len(X_test)}")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)
    results = []

    for name, model in build_models().items():
        cv_scores = cross_val_score(model, X_train, y_train, cv=cv, scoring="accuracy")
        model.fit(X_train, y_train)
        test_pred = model.predict(X_test)
        test_acc = accuracy_score(y_test, test_pred)

        print(f"\n=== {name} ===")
        print(f"5-fold CV accuracy on training data: {cv_scores.mean():.3f} (+/- {cv_scores.std():.3f})")
        print(f"Held-out test accuracy: {test_acc:.3f}")
        print(classification_report(y_test, test_pred, target_names=encoder.classes_, zero_division=0))

        results.append({
            "model": name,
            "cv_accuracy_mean": round(cv_scores.mean(), 3),
            "cv_accuracy_std": round(cv_scores.std(), 3),
            "test_accuracy": round(test_acc, 3),
        })

        file_name = name.lower().replace(" ", "_") + ".joblib"
        joblib.dump(model, MODELS_DIR / file_name)

    joblib.dump(encoder, MODELS_DIR / "label_encoder.joblib")

    results_df = pd.DataFrame(results).sort_values("test_accuracy", ascending=False)
    print("\n=== Model comparison ===")
    print(results_df.to_string(index=False))
    results_df.to_csv(RESULTS_DIR / "model_comparison.csv", index=False)
    print("\nSaved:", RESULTS_DIR / "model_comparison.csv")
    print("Saved models to:", MODELS_DIR)


if __name__ == "__main__":
    main()
