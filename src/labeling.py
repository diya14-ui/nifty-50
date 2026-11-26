"""
ML Phase 3 - label each company-year as Strong / Average / Weak.

NOTE: labeling stocks as Undervalued / Fairly Valued / Overvalued needs a
market price (to compare against earnings or book value). This annual-report
dataset has no historical stock-price data in it, only fundamentals - so
that label is produced separately, from a live price, in src/valuation_app.py
and src/fetch_market_data.py.

Here, each company-year is instead scored on fundamentals that investors use
as valuation drivers (profitability, efficiency, cash generation, growth, low
leverage) and ranked against its peers in the SAME financial year. The top
third become "Strong", the middle third "Average", the bottom third "Weak".
This is a fundamentals-quality proxy, not a market valuation call, and is
documented as such so it is not mistaken for investment advice.

Output: data/processed/ml/labeled_data.csv

Run:  .venv\\Scripts\\python.exe src\\labeling.py
"""

import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FEATURES_FILE = BASE_DIR / "data" / "processed" / "ml" / "features.csv"
OUTPUT_FILE = BASE_DIR / "data" / "processed" / "ml" / "labeled_data.csv"

# Positive = higher is better for the score; negative = higher is worse.
SCORE_WEIGHTS = {
    "net_profit_margin": 1,
    "roe_pct": 1,
    "cash_flow_to_revenue": 1,
    "revenue_growth_yoy": 1,
    "pat_growth_yoy": 1,
    "debt_to_assets": -1,
}

LABELS = ["Weak", "Average", "Strong"]


def zscore(s: pd.Series) -> pd.Series:
    std = s.std(ddof=0)
    if std == 0 or pd.isna(std):
        return s * 0
    return (s - s.mean()) / std


def main():
    df = pd.read_csv(FEATURES_FILE)

    # 1. Z-score every scoring feature within its own financial year, so a
    #    company is only compared against its peers in that same year.
    df["composite_score"] = 0.0
    for field, weight in SCORE_WEIGHTS.items():
        df["composite_score"] += weight * df.groupby("financial_year")[field].transform(zscore)

    # 2. Rank into 3 equal-sized groups per year (tertiles).
    df["fundamental_tier"] = (
        df.groupby("financial_year")["composite_score"]
        .transform(lambda s: pd.qcut(s, 3, labels=LABELS))
    )

    print("Label counts (overall):")
    print(df["fundamental_tier"].value_counts())
    print("\nLabel counts by financial year:")
    print(pd.crosstab(df["financial_year"], df["fundamental_tier"]))

    df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
    print("\nSaved:", OUTPUT_FILE)


if __name__ == "__main__":
    main()
