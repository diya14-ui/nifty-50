"""
ML Phase 1 - clean the extracted financial dataset down to a reliable subset.

Of the 50 NIFTY companies, 10 are dropped because too few of their company-years
have the four fields every later step needs (revenue/income, PAT, total assets,
operating cash flow). This is decided purely from the QA/extraction results in
data/processed/extraction/, not by guessing or filling in numbers.

Output: data/processed/ml/clean_financial_data.csv
  - one row per company-year that has all 4 required fields
  - only the 40 kept companies

Run:  .venv\\Scripts\\python.exe src\\data_cleaning.py
"""

import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_FILE = BASE_DIR / "data" / "processed" / "extraction" / "financial_data_wide.csv"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "ml"
OUTPUT_FILE = OUTPUT_DIR / "clean_financial_data.csv"

# 1. The 10 companies excluded, and why (from qa_company_summary.csv +
#    a direct check of how many usable company-years each company has).
EXCLUDED_SYMBOLS = {
    "BAJAJ-AUTO": "0 of 5 years have all 4 required fields",
    "BSE":        "0 of 5 years have all 4 required fields",
    "HDFCLIFE":   "0 of 5 years have all 4 required fields (insurance-form statements)",
    "HINDALCO":   "0 of 5 years have all 4 required fields",
    "SBILIFE":    "0 of 5 years have all 4 required fields (insurance-form statements)",
    "COALINDIA":  "only 1 of 5 years usable",
    "INDIGO":     "only 1 of 5 years usable",
    "TATACONSUM": "only 1 of 5 years usable",
    "JIOFIN":     "only 3 of 5 years even have a report, and only 2 are usable",
    "AXISBANK":   "only 2 of 5 years usable (bank statement layout)",
}

# 2. The 4 fields every row must have. revenue/income falls back to total_income
#    when revenue_from_operations is blank (same rule the extraction QA used).
REQUIRED_FIELDS = ["revenue_or_income", "pat", "total_assets", "operating_cash_flow"]


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(INPUT_FILE)
    print("Rows in financial_data_wide.csv:", len(df), "| companies:", df["nse_symbol"].nunique())

    # 3. Drop the 10 excluded companies
    df = df[~df["nse_symbol"].isin(EXCLUDED_SYMBOLS)].copy()
    print("\nExcluded companies:")
    for sym, reason in EXCLUDED_SYMBOLS.items():
        print(f"  {sym:<12} {reason}")
    print("\nCompanies kept:", df["nse_symbol"].nunique())

    # 4. Apply the revenue/income fallback and keep only rows with all 4 fields
    df["revenue_or_income"] = df["revenue_from_operations"].fillna(df["total_income"])
    clean = df.dropna(subset=REQUIRED_FIELDS).copy()

    print("\nCompany-years kept:", len(clean), "of", len(df))
    per_company = clean.groupby("nse_symbol")["financial_year"].nunique().sort_values()
    print("\nUsable years per company (lowest first):")
    print(per_company.to_string())

    if per_company.min() < 2:
        raise ValueError("A kept company has fewer than 2 usable years - cannot compute growth features.")

    clean.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
    print("\nSaved:", OUTPUT_FILE)


if __name__ == "__main__":
    main()
