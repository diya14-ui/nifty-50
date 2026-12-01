"""
GUI - type a NIFTY-50 company and see its valuation.

Two independent signals are shown, clearly labeled, because they answer
different questions:

  1. Price-based valuation (Undervalued / Fairly Valued / Overvalued)
     Uses the stock's current trailing P/E and price-to-book, compared
     against all 50 NIFTY companies (data/processed/market/live_market_data.csv,
     made by fetch_market_data.py). This is the real market-price answer.

  2. Fundamentals quality (Weak / Average / Strong)
     The trained Logistic Regression model's prediction from the company's
     latest annual-report fundamentals (data/processed/ml/labeled_data.csv).
     Only available for the 40 companies kept in src/data_cleaning.py; the
     other 10 show "not available" here.

Run:  .venv\\Scripts\\python.exe src\\valuation_app.py
(fetch_market_data.py, and the ML pipeline scripts, should be run at least
once before this so the CSVs/models it reads exist.)
"""

import sys
import tkinter as tk
from tkinter import ttk
from pathlib import Path

import joblib
import pandas as pd

# When packaged as an .exe (PyInstaller), the data/model files are unpacked next to the program.
BASE_DIR = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
COMPANIES_FILE = BASE_DIR / "data" / "processed" / "nifty50_companies_verified.csv"
MARKET_FILE = BASE_DIR / "data" / "processed" / "market" / "live_market_data.csv"
LABELED_FILE = BASE_DIR / "data" / "processed" / "ml" / "labeled_data.csv"
MODELS_DIR = BASE_DIR / "models"

FEATURE_COLS = [
    "net_profit_margin", "asset_turnover", "cash_flow_to_revenue",
    "roe_pct", "debt_to_assets", "revenue_growth_yoy", "pat_growth_yoy",
]
PRICE_LABELS = ["Undervalued", "Fairly Valued", "Overvalued"]


def zscore(s: pd.Series) -> pd.Series:
    std = s.std(ddof=0)
    return (s - s.mean()) / std if std else s * 0


class ValuationData:
    """Loads everything once at startup; GUI code never touches a file directly."""

    def __init__(self):
        self.companies = pd.read_csv(COMPANIES_FILE)
        self.market = pd.read_csv(MARKET_FILE).set_index("nse_symbol")

        # Price-based tertile cutoffs, computed once from the whole NIFTY-50
        # population that has both a P/E and a P/B (a handful of loss-making
        # companies have no trailing P/E and are left out of this ranking).
        priced = self.market.dropna(subset=["trailing_pe", "price_to_book"]).copy()
        priced["price_score"] = zscore(priced["trailing_pe"]) + zscore(priced["price_to_book"])
        priced["price_tier"] = pd.qcut(priced["price_score"], 3, labels=PRICE_LABELS)
        self.price_tier_by_symbol = priced["price_tier"].to_dict()
        self._score_cuts = priced["price_score"].quantile([1 / 3, 2 / 3]).tolist()

        # Latest-year fundamentals + ML model, for the 40 companies that have it.
        self.features = pd.read_csv(LABELED_FILE)
        self.latest_fy = (
            self.features.sort_values("fy_order")
            .groupby("nse_symbol")
            .tail(1)
            .set_index("nse_symbol")
        )
        self.model = joblib.load(MODELS_DIR / "logistic_regression.joblib")
        self.encoder = joblib.load(MODELS_DIR / "label_encoder.joblib")

    def search(self, text: str) -> pd.DataFrame:
        text = text.strip().lower()
        if not text:
            return self.companies
        mask = (
            self.companies["nse_symbol"].str.lower().str.contains(text)
            | self.companies["company_name"].str.lower().str.contains(text)
        )
        return self.companies[mask]

    def price_tier_for_score(self, score: float) -> str:
        if score <= self._score_cuts[0]:
            return PRICE_LABELS[0]
        if score <= self._score_cuts[1]:
            return PRICE_LABELS[1]
        return PRICE_LABELS[2]

    def live_quote(self, symbol: str):
        """Try a fresh quote for just this one stock; fall back to the cached
        reference row (from the last fetch_market_data.py run) if offline."""
        ticker = self.companies.loc[self.companies["nse_symbol"] == symbol, "yahoo_ticker"].iloc[0]
        cached = self.market.loc[symbol] if symbol in self.market.index else None
        try:
            import yfinance as yf
            info = yf.Ticker(ticker).info
            price = info.get("currentPrice") or info.get("regularMarketPrice")
            pe = info.get("trailingPE")
            pb = info.get("priceToBook")
            if price is None:
                raise ValueError("no live price returned")
            return {"price": price, "trailing_pe": pe, "price_to_book": pb, "live": True}
        except Exception:
            if cached is None:
                return None
            return {"price": cached["price"], "trailing_pe": cached["trailing_pe"],
                    "price_to_book": cached["price_to_book"], "live": False}

    def fundamental_tier(self, symbol: str):
        if symbol not in self.latest_fy.index:
            return None
        row = self.latest_fy.loc[symbol]
        X = row[FEATURE_COLS].to_frame().T
        pred = self.model.predict(X)[0]
        tier = self.encoder.inverse_transform([pred])[0]
        return tier, row["financial_year"]


class ValuationApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("NIFTY-50 Valuation Checker")
        self.geometry("560x520")
        self.data = ValuationData()
        self._build_ui()

    def _build_ui(self):
        pad = {"padx": 10, "pady": 6}

        tk.Label(self, text="Type a company name or NSE symbol:", font=("Segoe UI", 10, "bold")).pack(anchor="w", **pad)

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", self._on_type)
        entry = tk.Entry(self, textvariable=self.search_var, font=("Segoe UI", 11))
        entry.pack(fill="x", **pad)
        entry.focus()

        self.listbox = tk.Listbox(self, height=8)
        self.listbox.pack(fill="x", padx=10)
        self.listbox.bind("<<ListboxSelect>>", self._on_select)
        self._refresh_list(self.data.companies)

        tk.Button(self, text="Check Valuation", command=self._check, bg="#2c6e49", fg="white",
                  font=("Segoe UI", 10, "bold")).pack(**pad)

        self.result = tk.Text(self, height=14, wrap="word", font=("Consolas", 10), state="disabled")
        self.result.pack(fill="both", expand=True, padx=10, pady=6)

        tk.Label(self, text="For research and education - not investment advice.",
                 fg="#888888", font=("Segoe UI", 8)).pack(pady=(0, 6))

        self.selected_symbol = None

    def _refresh_list(self, df: pd.DataFrame):
        self.listbox.delete(0, tk.END)
        for _, row in df.iterrows():
            self.listbox.insert(tk.END, f"{row['nse_symbol']} - {row['company_name']}")

    def _on_type(self, *_args):
        self._refresh_list(self.data.search(self.search_var.get()))

    def _on_select(self, _event):
        selection = self.listbox.curselection()
        if not selection:
            return
        text = self.listbox.get(selection[0])
        self.selected_symbol = text.split(" - ")[0]

    def _write(self, text: str):
        self.result.configure(state="normal")
        self.result.delete("1.0", tk.END)
        self.result.insert(tk.END, text)
        self.result.configure(state="disabled")

    def _check(self):
        symbol = self.selected_symbol
        if not symbol:
            visible = self.data.search(self.search_var.get())
            if len(visible) == 1:
                symbol = visible.iloc[0]["nse_symbol"]
        if not symbol:
            self._write("Pick a company from the list first (click it), then press Check Valuation.")
            return

        company = self.data.companies.set_index("nse_symbol").loc[symbol]
        lines = [f"{company['company_name']}  ({symbol})", f"Sector: {company['sector']}", ""]

        quote = self.data.live_quote(symbol)
        if quote is None:
            lines.append("No price data available for this company.")
        else:
            source = "live" if quote["live"] else "cached (offline - run fetch_market_data.py to refresh)"
            lines.append(f"Price: Rs {quote['price']:.2f}  [{source}]")
            pe = quote["trailing_pe"]
            pb = quote["price_to_book"]
            lines.append(f"Trailing P/E: {pe:.2f}" if pe else "Trailing P/E: not available (no positive earnings)")
            lines.append(f"Price-to-Book: {pb:.2f}" if pb else "Price-to-Book: not available")

            if pe and pb:
                score = zscore_single(pe, symbol, self.data, "trailing_pe") + zscore_single(pb, symbol, self.data, "price_to_book")
                tier = self.data.price_tier_for_score(score)
                lines.append(f"\n>> Price-based valuation vs NIFTY-50 peers: {tier.upper()}")
            else:
                lines.append("\n>> Price-based valuation: not available (missing P/E or P/B)")

        lines.append("")
        fundamentals = self.data.fundamental_tier(symbol)
        if fundamentals:
            tier, fy = fundamentals
            lines.append(f">> Fundamentals quality (ML model, {fy}): {tier.upper()}")
        else:
            lines.append(">> Fundamentals quality: not available (one of the 10 excluded companies)")

        self._write("\n".join(lines))


def zscore_single(value, symbol, data: ValuationData, field):
    """Where this symbol sits against the cached peer distribution for `field`."""
    series = data.market[field].dropna()
    std = series.std(ddof=0)
    if not std:
        return 0.0
    return (value - series.mean()) / std


def main():
    ValuationApp().mainloop()


if __name__ == "__main__":
    main()
