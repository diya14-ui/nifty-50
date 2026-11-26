"""
NIFTY-50 Stock Valuation Analysis - pipeline entry point.

Runs the machine-learning half of the project end to end, in order:

  1. data_cleaning.py       keep the 40 companies with usable fundamentals
  2. feature_engineering.py compute financial ratios and growth features
  3. labeling.py             rank each company-year into Weak/Average/Strong
  4. model_training.py       train and compare 3 classifiers
  5. model_evaluation.py     save confusion matrices and feature importance

This assumes the annual-report data has already been downloaded and
extracted (data/processed/extraction/) - see README.md "How It Works" for
that earlier, one-time phase. Live market prices are fetched separately
(see fetch_market_data.py / valuation_app.py below), since they need
internet access and change every trading day.

Run:  .venv\\Scripts\\python.exe main.py
"""

import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PYTHON = sys.executable

PIPELINE = [
    "src/data_cleaning.py",
    "src/feature_engineering.py",
    "src/labeling.py",
    "src/model_training.py",
    "src/model_evaluation.py",
]


def main():
    for script in PIPELINE:
        print(f"\n{'=' * 60}\nRunning {script}\n{'=' * 60}")
        result = subprocess.run([PYTHON, script], cwd=BASE_DIR)
        if result.returncode != 0:
            print(f"\n{script} failed (exit code {result.returncode}); stopping.")
            sys.exit(result.returncode)

    print(f"\n{'=' * 60}")
    print("Pipeline complete. Results:")
    print("  reports/results/model_comparison.csv")
    print("  reports/graphs/")
    print("\nTo check live valuations in the GUI:")
    print("  .venv\\Scripts\\python.exe src\\fetch_market_data.py   (refresh prices)")
    print("  .venv\\Scripts\\python.exe src\\valuation_app.py")


if __name__ == "__main__":
    main()
