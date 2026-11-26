"""
ML Phase 5 - visual evaluation of the trained models.

Re-creates the same train/test split used in model_training.py (same
random_state, same code) so the test rows line up with the saved models,
then draws a confusion matrix for each model and a feature-importance
chart for the Random Forest.

Outputs: reports/graphs/confusion_matrix_<model>.png, feature_importance.png

Run:  .venv\\Scripts\\python.exe src\\model_evaluation.py
(after model_training.py)
"""

import joblib
import matplotlib.pyplot as plt
import pandas as pd
from pathlib import Path

from sklearn.metrics import ConfusionMatrixDisplay
from sklearn.model_selection import train_test_split

from model_training import FEATURE_COLS, LABEL_COL, LABELED_FILE, MODELS_DIR, RANDOM_STATE

BASE_DIR = Path(__file__).resolve().parent.parent
GRAPHS_DIR = BASE_DIR / "reports" / "graphs"


def main():
    GRAPHS_DIR.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(LABELED_FILE)
    X = df[FEATURE_COLS]
    encoder = joblib.load(MODELS_DIR / "label_encoder.joblib")
    y = encoder.transform(df[LABEL_COL])

    _, X_test, _, y_test = train_test_split(
        X, y, test_size=0.25, random_state=RANDOM_STATE, stratify=y
    )

    model_files = {
        "Decision Tree": "decision_tree.joblib",
        "Random Forest": "random_forest.joblib",
        "Logistic Regression": "logistic_regression.joblib",
    }

    for name, file_name in model_files.items():
        model = joblib.load(MODELS_DIR / file_name)
        fig, ax = plt.subplots(figsize=(5, 4))
        ConfusionMatrixDisplay.from_estimator(
            model, X_test, y_test, display_labels=encoder.classes_, ax=ax, cmap="Blues"
        )
        ax.set_title(f"{name} - confusion matrix (test set)")
        fig.tight_layout()
        out_path = GRAPHS_DIR / f"confusion_matrix_{file_name.replace('.joblib', '')}.png"
        fig.savefig(out_path, dpi=150)
        plt.close(fig)
        print("Saved:", out_path)

    # Feature importance from the Random Forest (easiest model to read this from).
    rf = joblib.load(MODELS_DIR / "random_forest.joblib")
    importances = pd.Series(rf.feature_importances_, index=FEATURE_COLS).sort_values()

    fig, ax = plt.subplots(figsize=(6, 4))
    importances.plot(kind="barh", ax=ax, color="#3b6ea5")
    ax.set_title("Random Forest - feature importance")
    ax.set_xlabel("importance")
    fig.tight_layout()
    out_path = GRAPHS_DIR / "feature_importance.png"
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    print("Saved:", out_path)

    print("\nFeature importance (Random Forest):")
    print(importances.sort_values(ascending=False).to_string())


if __name__ == "__main__":
    main()
