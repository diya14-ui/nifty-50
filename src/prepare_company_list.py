
import pandas as pd
from pathlib import Path
from datetime import date

# 1. Define project paths
BASE_DIR = Path(__file__).resolve().parent.parent

RAW_FILE = BASE_DIR / "data" / "raw" / "nifty50_official.csv"

OUTPUT_DIR = BASE_DIR / "data" / "processed"
OUTPUT_FILE = OUTPUT_DIR / "nifty50_companies_verified.csv"

# 2. Create output folder if it does not exist
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# 3. Read official NIFTY 50 CSV
df = pd.read_csv(RAW_FILE)

# 4. Clean column names
df.columns = df.columns.str.strip()

print("Original CSV columns:")
print(df.columns.tolist())

# 5. Identify required columns
column_lookup = {
    col.strip().lower(): col for col in df.columns
}

required_columns = ["company name", "industry", "symbol"]

for col in required_columns:
    if col not in column_lookup:
        raise ValueError(
            f"Required column '{col}' not found. "
            "Please check the official CSV headers."
        )

company_col = column_lookup["company name"]
industry_col = column_lookup["industry"]
symbol_col = column_lookup["symbol"]

# 6. Identify optional ISIN column
isin_col = column_lookup.get("isin code")

# 7. Prepare the final company list
final_df = pd.DataFrame()

final_df["company_name"] = (
    df[company_col].astype(str).str.strip()
)

final_df["nse_symbol"] = (
    df[symbol_col].astype(str).str.strip().str.upper()
)

# Yahoo Finance ticker format for NSE stocks
final_df["yahoo_ticker"] = (
    final_df["nse_symbol"] + ".NS"
)

# Preserve official NSE industry classification
final_df["sector"] = (
    df[industry_col].astype(str).str.strip()
)

# Store ISIN where available
if isin_col:
    final_df["isin"] = (
        df[isin_col].fillna("").astype(str).str.strip()
    )
else:
    final_df["isin"] = ""

# 8. Record verification date
final_df["verification_date"] = date.today().isoformat()

# 9. Remove completely blank rows
final_df = final_df.dropna(
    subset=["company_name", "nse_symbol"]
)

final_df = final_df[
    (final_df["company_name"] != "") &
    (final_df["nse_symbol"] != "")
]

# 10. Check duplicates
duplicate_symbols = final_df[
    final_df["nse_symbol"].duplicated()
]

print("\nDuplicate NSE symbols:", len(duplicate_symbols))

# 11. Validate company count
print("Total companies found:", len(final_df))

if len(final_df) != 50:
    raise ValueError(
        "Expected exactly 50 NIFTY companies. "
        f"Found {len(final_df)}. Check the downloaded CSV."
    )

if final_df["nse_symbol"].nunique() != 50:
    raise ValueError("Duplicate NSE symbols found!")

# 12. Check missing information
print("\nMissing values:")
print(final_df.isnull().sum())

# 13. Save verified CSV
final_df.to_csv(
    OUTPUT_FILE,
    index=False,
    encoding="utf-8-sig"
)

# 14. Display final result
print("\nFirst five companies:")
print(final_df.head().to_string(index=False))

print("\nVerified company list saved successfully!")
print("File location:", OUTPUT_FILE)
