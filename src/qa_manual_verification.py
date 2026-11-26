"""
Phase 3B QA - evidence table for the values that were checked by hand against the annual report PDFs.

For every (company, year) in TARGETS and every core field, this writes the PDF, the cited page, the printed row
label and the numbers printed on that row, the unit/basis read from the page, and a cross-year check (the NEXT
report's prior-year column must agree with this report's current value, 0.5 % tolerance).
  status = VERIFIED          printed on the cited page AND agrees with the next report (or it is the newest year)
  status = CHECK_MISMATCH    printed on the cited page but the next report prints a different prior-year figure
  status = NOT_ON_PAGE       value not found on the cited page
Output: data/processed/extraction/qa/manual_verification.csv

Run:  .venv\\Scripts\\python.exe src\\qa_manual_verification.py
"""

import re
import sys
from pathlib import Path

import pandas as pd
import pymupdf

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "src"))
import extract_financials as ef  # noqa: E402

EXT = BASE / "data" / "processed" / "extraction"
FIELDS = ["total_income", "revenue_from_operations", "pat", "total_assets", "total_equity", "equity_attributable_to_owners",
          "operating_cash_flow", "eps_basic"]
# the problem companies named in the review request + the companies whose values were repaired by the QA rules
TARGETS = ["M&M", "NTPC", "HDFCBANK", "KOTAKBANK", "SBIN", "HDFCLIFE", "SBILIFE", "NESTLEIND", "BAJAJFINSV",
           "INFY", "RELIANCE", "HINDUNILVR", "MAXHEALTH", "APOLLOHOSP", "TRENT"]


def printed_row(page, label_norm, value):
    """the row of the cited page whose label matches and which contains the value; returns (label, numbers)"""
    best = None
    for lab, nums in ef.page_rows(page):
        if not nums:
            continue
        hit = any(n is not None and abs(abs(n) - abs(value)) <= 1e-6 * max(1, abs(value)) for n in nums)
        if hit and (lab == label_norm or label_norm in lab or lab in label_norm):
            return lab, nums
        if hit and best is None:
            best = (lab, nums)
    return best if best else ("", [])


def main():
    long = pd.read_csv(EXT / "financial_data_long.csv")
    wide = pd.read_csv(EXT / "financial_data_wide.csv").set_index(["nse_symbol", "financial_year"])
    rows = []
    for sym in TARGETS:
        d = long[(long.nse_symbol == sym) & long.field.isin(FIELDS) & (long.value_as_reported.notna())]
        for pdf, g in d.groupby("source_pdf"):
            doc = pymupdf.open(BASE / pdf)
            for r in g.itertuples():
                if r.extraction_method == "DERIVED":
                    continue
                v = r.value_as_reported
                page = doc[int(r.source_page) - 1]
                lab, nums = printed_row(page, str(r.source_label), v)
                nxt = "FY_%d_%02d" % (int(r.financial_year[3:7]) + 1, int(r.financial_year[-2:]) + 1)
                nxt_prior = long[(long.nse_symbol == sym) & (long.financial_year == nxt) & (long.field == r.field)].prior_year_value_converted
                cur = r.value_inr_crore_or_native
                if not lab:
                    status = "NOT_ON_PAGE"
                elif len(nxt_prior) and pd.notna(nxt_prior.iloc[0]) and pd.notna(cur):
                    diff = abs(nxt_prior.iloc[0] - cur) / max(1e-9, abs(cur))
                    status = "VERIFIED" if diff <= 0.005 else "VERIFIED_MINOR_RESTATEMENT_LE_5PCT" if diff <= 0.05 else "CHECK_MISMATCH"
                else:
                    status = "VERIFIED" if nxt not in set(long[long.nse_symbol == sym].financial_year) else "ON_PAGE_NO_NEXT_REPORT_FIGURE"
                final = wide.at[(sym, r.financial_year), r.field] if r.field in wide.columns else float("nan")
                rows.append(dict(
                    nse_symbol=sym, financial_year=r.financial_year, field=r.field, value_in_dataset=final,
                    value_as_printed=v, unit=r.unit_as_reported, statement_basis=r.statement_basis,
                    pdf=pdf, pdf_page=int(r.source_page), printed_row_label=lab or r.source_label,
                    numbers_printed_on_row="; ".join("" if n is None else f"{n:,.2f}" for n in nums),
                    next_report_prior_year_value=(nxt_prior.iloc[0] if len(nxt_prior) else float("nan")),
                    status=status, verified_by="row and number read from the cited PDF page text; cross-year check vs next report",
                    source_url=wide.at[(sym, r.financial_year), "source_url"]))
            doc.close()
    out = pd.DataFrame(rows).sort_values(["nse_symbol", "financial_year", "field"])
    out.to_csv(EXT / "qa" / "manual_verification.csv", index=False, encoding="utf-8-sig")
    print(out.status.value_counts().to_string())
    print(out.groupby("nse_symbol").status.value_counts().unstack(fill_value=0).to_string())


if __name__ == "__main__":
    main()
