"""
ML Phase 2 - turn the cleaned financial rows into model-ready ratios.

Everything here is a plain ratio or a year-on-year percentage change; nothing
is predicted or guessed. A few inputs (ROE, debt) are still blank for some
company-years - those are filled with the sector median and flagged, which is
a simple, honest way to keep the small dataset usable.

Output: data/processed/ml/features.csv

Run:  .venv\\Scripts\\python.exe src\\feature_engineering.py
"""

import re
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CLEAN_FILE = BASE_DIR / "data" / "processed" / "ml" / "clean_financial_data.csv"
COMPANIES_FILE = BASE_DIR / "data" / "processed" / "nifty50_companies_verified.csv"
OUTPUT_FILE = BASE_DIR / "data" / "processed" / "ml" / "features.csv"


def fy_start_year(fy: str) -> int:
    """'FY_2021_22' -> 2021, so financial years sort in time order."""
    m = re.match(r"FY_(\d{4})_(\d{2})", fy)
    return int(m.group(1))


def main():
    df = pd.read_csv(CLEAN_FILE)
    companies = pd.read_csv(COMPANIES_FILE)[["nse_symbol", "sector"]]
    df = df.merge(companies, on="nse_symbol", how="left")

    # 1. Basic ratios (all from the 4 required fields, so these are never blank)
    df["net_profit_margin"] = df["pat"] / df["revenue_or_income"]
    df["asset_turnover"] = df["revenue_or_income"] / df["total_assets"]
    df["cash_flow_to_revenue"] = df["operating_cash_flow"] / df["revenue_or_income"]

    # 2. ROE: use the reported figure; if blank, compute PAT / equity where equity
    #    is available. A handful of reported values are clearly mis-extracted
    #    (e.g. ULTRACEMCO shows -5925% and 1278% for two years) - no real NIFTY
    #    company's ROE is outside roughly -100% to 100%, so those are treated as
    #    missing too, same as a blank value, and filled with the sector median.
    total_equity_any = df["total_equity"].fillna(df["equity_attributable_to_owners"])
    computed_roe = (df["pat"] / total_equity_any) * 100
    df["roe_pct"] = df["roe_reported_pct"].fillna(computed_roe)
    df.loc[df["roe_pct"].abs() > 100, "roe_pct"] = pd.NA
    df["roe_was_imputed"] = df["roe_pct"].isna()
    df["roe_pct"] = df.groupby("sector")["roe_pct"].transform(lambda s: s.fillna(s.median()))
    df["roe_pct"] = df["roe_pct"].fillna(df["roe_pct"].median())

    # 3. Leverage: total debt / total assets (total_assets is always present here).
    df["debt_to_assets"] = df["total_debt"] / df["total_assets"]
    df["debt_was_imputed"] = df["debt_to_assets"].isna()
    df["debt_to_assets"] = df.groupby("sector")["debt_to_assets"].transform(lambda s: s.fillna(s.median()))
    df["debt_to_assets"] = df["debt_to_assets"].fillna(df["debt_to_assets"].median())

    # 4. Year-on-year growth, company by company, in time order.
    df["fy_order"] = df["financial_year"].apply(fy_start_year)
    df = df.sort_values(["nse_symbol", "fy_order"])

    prev_revenue = df.groupby("nse_symbol")["revenue_or_income"].shift(1)
    prev_pat = df.groupby("nse_symbol")["pat"].shift(1)
    df["revenue_growth_yoy"] = (df["revenue_or_income"] - prev_revenue) / prev_revenue.abs()
    df["pat_growth_yoy"] = (df["pat"] - prev_pat) / prev_pat.abs()

    # First year on record for a company has no prior year: mark it and treat
    # growth as "unknown" (0) rather than dropping the row.
    df["has_prior_year"] = prev_revenue.notna()
    df["revenue_growth_yoy"] = df["revenue_growth_yoy"].fillna(0.0)
    df["pat_growth_yoy"] = df["pat_growth_yoy"].fillna(0.0)

    # 5. A few ratios can be extreme (e.g. PAT growth off a tiny prior-year base).
    #    Clip to a sane range so one outlier company-year doesn't dominate the model.
    for col in ["net_profit_margin", "cash_flow_to_revenue", "revenue_growth_yoy", "pat_growth_yoy"]:
        df[col] = df[col].clip(-3, 3)

    feature_cols = [
        "net_profit_margin", "asset_turnover", "cash_flow_to_revenue",
        "roe_pct", "debt_to_assets", "revenue_growth_yoy", "pat_growth_yoy",
    ]
    keep_cols = ["nse_symbol", "company_name", "sector", "financial_year", "fy_order",
                 "has_prior_year", "roe_was_imputed", "debt_was_imputed"] + feature_cols
    out = df[keep_cols].copy()

    print("Rows:", len(out))
    print("\nFeature summary:")
    print(out[feature_cols].describe().T[["mean", "std", "min", "max"]])
    print("\nRows using an imputed ROE:", int(out["roe_was_imputed"].sum()))
    print("Rows using an imputed debt ratio:", int(out["debt_was_imputed"].sum()))
    print("Rows with no prior year (growth set to 0):", int((~out["has_prior_year"]).sum()))

    out.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
    print("\nSaved:", OUTPUT_FILE)


if __name__ == "__main__":
    main()
