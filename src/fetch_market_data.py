"""
Live market data - fetches the CURRENT stock price, trailing P/E and
price-to-book for all 50 NIFTY companies from Yahoo Finance, and saves it
as a small reference table the GUI (valuation_app.py) reads from.

This is the one place real market prices enter the project. Everything
else in src/ works only from the annual-report fundamentals already
extracted into data/processed/extraction/.

Needs internet access. Re-run it to refresh the reference table (prices
move every trading day; nothing else about the project depends on running
this often).

Output: data/processed/market/live_market_data.csv

Run:  .venv\\Scripts\\python.exe src\\fetch_market_data.py
"""

import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf

BASE_DIR = Path(__file__).resolve().parent.parent
COMPANIES_FILE = BASE_DIR / "data" / "processed" / "nifty50_companies_verified.csv"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "market"
OUTPUT_FILE = OUTPUT_DIR / "live_market_data.csv"


def fetch_one(ticker: str) -> dict:
    info = yf.Ticker(ticker).info
    return {
        "price": info.get("currentPrice") or info.get("regularMarketPrice"),
        "trailing_pe": info.get("trailingPE"),
        "price_to_book": info.get("priceToBook"),
        "trailing_eps": info.get("trailingEps"),
        "book_value_per_share": info.get("bookValue"),
        "market_cap_cr": (info.get("marketCap") or 0) / 1e7 or None,
    }


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    companies = pd.read_csv(COMPANIES_FILE)

    rows = []
    for _, row in companies.iterrows():
        ticker = row["yahoo_ticker"]
        try:
            data = fetch_one(ticker)
            status = "OK"
        except Exception as exc:  # noqa: BLE001 - this is a best-effort network fetch
            data = {"price": None, "trailing_pe": None, "price_to_book": None,
                    "trailing_eps": None, "book_value_per_share": None, "market_cap_cr": None}
            status = f"FAILED: {exc}"
        rows.append({"nse_symbol": row["nse_symbol"], "yahoo_ticker": ticker,
                      "company_name": row["company_name"], "sector": row["sector"],
                      "status": status, **data})
        print(f"{row['nse_symbol']:<12} {status}")
        time.sleep(0.2)  # be polite to the free Yahoo endpoint

    out = pd.DataFrame(rows)
    out["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    failed = out[out["status"] != "OK"]
    print(f"\nFetched {len(out) - len(failed)} of {len(out)} companies.")
    if len(failed):
        print("Failed:", ", ".join(failed["nse_symbol"]))

    out.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
    print("Saved:", OUTPUT_FILE)


if __name__ == "__main__":
    main()
