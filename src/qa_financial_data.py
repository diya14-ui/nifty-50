"""
Phase 3B QA - annual financial data validation (no new data is collected; PDFs are only read).

Writes to data/processed/extraction/qa/ :
  value_verification.csv     every extracted value re-checked against the cited PDF page
  qa_flag_review.csv         one row per QA flag with the exact reason and the numbers involved
  qa_company_status.csv      company-wise verification status
  qa_year_coverage.csv       financial-year-wise coverage
  qa_field_missing.csv       field-wise missing values
  qa_remaining_issues.csv    remaining errors / unresolved mismatches (+ the reason values are blank)
  qa_summary.txt             short text summary

Value check: the number must appear (as printed, ignoring commas / brackets / sign) on the page the extractor cited.
This proves the number really is on that page; it does not prove the row is the right one, so QA flags and the
manual verification list (manual_verification.csv, written by hand-checked entries) complement it.

Run:  .venv\\Scripts\\python.exe src\\qa_financial_data.py
"""

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pymupdf

BASE = Path(__file__).resolve().parent.parent
EXT = BASE / "data" / "processed" / "extraction"
QA = EXT / "qa"
NUM = re.compile(r"\(?-?\d[\d,]*\.?\d*\)?")
CORE = ["revenue_or_income", "pat", "total_assets", "total_equity_any", "operating_cash_flow"]


def numbers_on_page(text):
    out = set()
    for tok in NUM.findall(text):
        t = tok.strip("()").replace(",", "")
        try:
            out.add(abs(float(t)))
        except ValueError:
            pass
    return out


def verify_values(long):
    rows, cache = [], {}
    ok_methods = long.extraction_method.fillna("direct")
    for pdf, grp in long.groupby("source_pdf"):
        try:
            doc = pymupdf.open(BASE / pdf)
        except Exception as e:
            for r in grp.itertuples():
                rows.append((r.Index, "PDF_UNREADABLE", str(e)[:60]))
            continue
        pages = {}
        for r in grp.itertuples():
            if ok_methods[r.Index] == "DERIVED":
                rows.append((r.Index, "DERIVED_NOT_CHECKED", "sum of rows on the page"))
                continue
            pg = int(r.source_page) - 1
            if pg not in pages:
                pages[pg] = numbers_on_page(doc[pg].get_text()) if 0 <= pg < doc.page_count else set()
            v = r.value_as_reported
            if pd.isna(v):
                rows.append((r.Index, "NO_VALUE", ""))
            elif any(abs(abs(v) - x) <= 1e-6 * max(1, abs(v)) for x in pages[pg]):
                rows.append((r.Index, "VERIFIED_ON_PAGE", ""))
            else:
                rows.append((r.Index, "NOT_FOUND_ON_PAGE", "value not printed on cited page"))
        doc.close()
    res = pd.DataFrame(rows, columns=["idx", "verification", "detail"]).set_index("idx")
    return long.join(res)


def flag_review(w, long):
    """One row per flag with the exact numbers behind it."""
    pri = long.pivot_table(index=["nse_symbol", "financial_year"], columns="field",
                           values="prior_year_value_converted", aggfunc="first")
    wi = w.set_index(["nse_symbol", "financial_year"])
    out = []
    for (sym, fy), r in wi.iterrows():
        flags = [f.strip() for f in str(r.qa_flags if pd.notna(r.qa_flags) else "").split(";") if f.strip()]
        for fl in flags:
            kind = re.sub(r"\[.*", "", fl)
            detail = ""
            fl_extra = {}
            if kind == "prior_col_differs_from_previous_year":
                prev = (sym, "FY_%d_%02d" % (int(fy[3:7]) - 1, int(fy[-2:]) - 1))
                parts, worst = [], 0.0
                for f in re.findall(r"\[(.*?)\]", fl)[0].split(","):
                    a = pri.loc[(sym, fy), f] if (sym, fy) in pri.index and f in pri.columns else np.nan
                    b = wi.at[prev, f] if prev in wi.index else np.nan
                    parts.append(f"{f}: this report's prior-year column={a:,.2f} vs previous report's value={b:,.2f}")
                    if b:
                        worst = max(worst, abs(a - b) / abs(b))
                detail = " | ".join(parts)
                basis_changed = (wi.at[prev, "basis_PL"], wi.at[prev, "basis_BS"]) != (r.basis_PL, r.basis_BS) if prev in wi.index else False
                assess = ("NEGLIGIBLE_LE_5PCT_rounding_or_reclassification" if worst <= 0.05 else
                          "BASIS_SWITCH_consolidated_vs_standalone" if basis_changed else
                          "PROBABLE_RESTATEMENT_5_to_35PCT_check_note_in_report" if worst <= 0.35 else
                          "LIKELY_MISREAD_gt_35PCT_manual_check")
                fl_extra = dict(max_pct_diff=round(worst * 100, 1), basis_changed_vs_previous_report=bool(basis_changed), assessment=assess)
            elif kind == "assets_ne_equity_liabilities":
                detail = f"total_assets={r.total_assets:,.2f} vs total_equity_and_liabilities={r.total_equity_and_liabilities:,.2f}"
            elif kind == "pat_gt_revenue":
                detail = f"pat={r.pat:,.2f}, total_income={r.total_income}, revenue_from_operations={r.revenue_from_operations}"
            elif kind == "total_income_lt_revenue":
                detail = f"total_income={r.total_income:,.2f} < revenue_from_operations={r.revenue_from_operations:,.2f}"
            elif kind == "value_rejected":
                detail = str(r.rejected_values)
            out.append(dict(nse_symbol=sym, financial_year=fy, flag=kind, detail=detail, full_flag=fl, **(fl_extra if kind == "prior_col_differs_from_previous_year" else {}),
                            basis_PL=r.basis_PL, basis_BS=r.basis_BS, source_pdf=r.source_pdf))
    return pd.DataFrame(out)


INVESTIGATIONS = """
## Investigated problems (request item 3)
| Item | Finding | Action | Status |
|---|---|---|---|
| M&M FY23-24, FY24-25 total equity and liabilities | The balance-sheet row held extra numbers (a note / side column), so 'last two numbers' picked 100.70 / 115.06. | Pair chosen by the accounting identity (total assets = total equity and liabilities, current and prior year). Now 2,36,300.73 and 2,77,586.27 crore. | FIXED |
| NTPC FY22-23 | The consolidated balance sheet page has no title, so it was classed 'unspecified' and the consolidated set was not recognised. | Untitled pages within 6 pages of a titled consolidated statement inherit the basis (NTPC FY22-23 and FY23-24 only). | FIXED (5/5 core fields) |
| NTPC FY23-24 | Two printed pages per PDF page; position-based row rebuilding fails. | Rows read from the PDF text order (NTPC FY23-24 only). | FIXED (5/5 core fields) |
| HDFCBANK, KOTAKBANK, SBIN | Bank statements have no 'total assets' / 'total income' labels and titles are unreliable. | Face pages found by content; unlabelled 'Total' rows read by position; equity = capital + reserves (labelled DERIVED). HDFC Bank is consolidated for all 5 years; Kotak for 4 of 5. | MOSTLY FIXED. Kotak FY21-22 unresolved (balance sheet rejected by the identity check). SBIN mixes standalone (FY21-22, 23-24, 24-25, 25-26) and consolidated (FY22-23): its consolidated statements are not read. |
| HDFCLIFE | IRDAI form layout (Form A-RA / A-PL / A-BS). | Form pages read for total assets, shareholders' funds, profit before/after tax and EPS. 4/5 core fields. | PARTIAL. Revenue (policyholders' total income) not extracted. |
| SBILIFE | Double-page spreads, mixed units, several forms on one PDF page. | Not reliably parsed; wrong total-assets values are blanked by the identity check. | UNRESOLVED (manual check needed) |
| Nestle FY25-26 EPS | 18.38 is correct as printed (PDF p.61 and p.119). The company issued 1:1 bonus shares in Aug 2025 and restated prior-year EPS (report p.125). | No value change. FY24-25 EPS (33.27) is pre-bonus; both years carry `eps_comparability_note`. | VERIFIED |
"""


def write_report(w2, v, fr, yc, fm, cs, br, manual):
    """Markdown QA report built from the QA tables."""
    def md(df):
        return df.to_string()
    L = ["# Phase 3B - Annual financial data QA report", "",
         f"Company-years: {len(w2)} (50 companies x 5 years). With a report: {(w2.status == 'READY').sum()}. "
         f"Unavailable and documented: {(w2.status != 'READY').sum()}.",
         "Annual data only (FY2021-22 to FY2025-26); no quarterly data, prices, labels or ML.", "",
         "## Verification status of company-years", "```", md(w2.verification_status.value_counts().to_frame("company_years")), "```", "",
         "Value check: every extracted value was searched on its cited PDF page: "
         + "; ".join(f"{k} {n}" for k, n in v.verification.value_counts().items()) + ".", "",
         "## Financial-year-wise coverage (core = revenue/income, PAT, total assets, equity, operating cash flow)", "```", md(yc), "```", "",
         "## Field-wise missing values (company-years with a report)", "```", md(fm), "```", "",
         "Reasons for blank values (every blank is listed in qa_blank_value_reasons.csv):", "```",
         md(br.assign(t=br.reason.str.split(r"[ :(]", n=1).str[0]).t.value_counts().to_frame("blank_cells")), "```",
         INVESTIGATIONS, "## Remaining flags (qa_flag_review.csv)", "```", md(fr.flag.value_counts().to_frame("flags")), "```", "",
         "Prior-year mismatch assessment:", "```",
         md(fr[fr.flag == "prior_col_differs_from_previous_year"].assessment.value_counts().to_frame("flags")), "```", "",
         "## Company-wise summary (qa_company_summary.csv)", "```", md(cs), "```", "",
         "## Manually verified values - sources and page references",
         f"manual_verification.csv holds {len(manual)} values for 15 companies: PDF path, PDF page, printed row label, the numbers printed on that row, "
         "unit, basis, source URL and a cross-year check against the next report. Status counts: "
         + "; ".join(f"{k} {n}" for k, n in manual.status.value_counts().items()) + ".", "",
         "## Known limitations",
         "- The cross-year check cannot tell which of two reports is right when they disagree; such cells stay flagged (not guessed).",
         "- Derived values (operating profit, total debt, total liabilities, bank equity, ROE) are labelled DERIVED and are never reported as printed.",
         "- Statements of one company-year can mix consolidated and standalone; see the mixed_statement_basis flag.",
         "- EPS is not comparable across bonus issues / splits; see eps_comparability_note."]
    (QA / "PHASE_3B_QA_REPORT.md").write_text("\n".join(L), encoding="utf-8")


def main():
    QA.mkdir(exist_ok=True)
    w = pd.read_csv(EXT / "financial_data_wide.csv")
    long = pd.read_csv(EXT / "financial_data_long.csv")
    manual_f = QA / "manual_verification.csv"
    manual = pd.read_csv(manual_f) if manual_f.exists() else pd.DataFrame()

    v = verify_values(long)
    v.to_csv(QA / "value_verification.csv", index=False, encoding="utf-8-sig")
    fr = flag_review(w, long)
    fr.to_csv(QA / "qa_flag_review.csv", index=False, encoding="utf-8-sig")

    # ---- company-wise status ----------------------------------------------------
    key = ["nse_symbol", "financial_year"]
    per = v.groupby(key).verification.value_counts().unstack(fill_value=0)
    for c in ("VERIFIED_ON_PAGE", "NOT_FOUND_ON_PAGE", "DERIVED_NOT_CHECKED"):
        if c not in per:
            per[c] = 0
    w2 = w.merge(per[["VERIFIED_ON_PAGE", "NOT_FOUND_ON_PAGE", "DERIVED_NOT_CHECKED"]].reset_index(), on=key, how="left")
    flagged = set(zip(fr.nse_symbol, fr.financial_year))
    if len(manual):
        bad = manual.status.isin(["CHECK_MISMATCH", "NOT_ON_PAGE"])
        mv_bad = set(zip(manual[bad].nse_symbol, manual[bad].financial_year))
        mv = set(zip(manual.nse_symbol, manual.financial_year)) - mv_bad
    else:
        mv, mv_bad = set(), set()

    def status(r):
        if r.status != "READY":
            return "UNAVAILABLE_DOCUMENTED"
        if (r.nse_symbol, r.financial_year) in mv_bad:
            return "MANUAL_CHECK_FOUND_ISSUES"
        if r.core_fields_found <= 2:
            return "UNRESOLVED_POOR_EXTRACTION"
        if (r.nse_symbol, r.financial_year) in flagged:
            return "FLAGGED_REVIEW" if (r.nse_symbol, r.financial_year) not in mv else "FLAGGED_MANUALLY_CHECKED"
        if (r.nse_symbol, r.financial_year) in mv:
            return "MANUALLY_VERIFIED"
        if r.NOT_FOUND_ON_PAGE and r.NOT_FOUND_ON_PAGE > 0:
            return "VALUES_NOT_ON_PAGE"
        return "AUTO_VERIFIED_NO_FLAGS"
    w2["verification_status"] = w2.apply(status, axis=1)
    cols = key + ["company_name", "status", "extraction_status", "core_fields_found", "basis_PL", "basis_BS",
                  "VERIFIED_ON_PAGE", "NOT_FOUND_ON_PAGE", "DERIVED_NOT_CHECKED", "qa_flags", "verification_status"]
    w2[cols].to_csv(QA / "qa_company_status.csv", index=False, encoding="utf-8-sig")

    cs = w2.groupby("nse_symbol").agg(
        years_with_report=("status", lambda s: (s == "READY").sum()),
        avg_core_fields=("core_fields_found", "mean"),
        flagged_years=("qa_flags", lambda s: (s.fillna("") != "").sum()),
        values_verified=("VERIFIED_ON_PAGE", "sum"), values_not_on_page=("NOT_FOUND_ON_PAGE", "sum"),
        worst_status=("verification_status", lambda s: sorted(s, key=lambda x: ["UNRESOLVED_POOR_EXTRACTION", "VALUES_NOT_ON_PAGE", "FLAGGED_REVIEW",
                                                                               "UNAVAILABLE_DOCUMENTED", "FLAGGED_MANUALLY_CHECKED",
                                                                               "AUTO_VERIFIED_NO_FLAGS", "MANUALLY_VERIFIED"].index(x) if x in ["UNRESOLVED_POOR_EXTRACTION", "VALUES_NOT_ON_PAGE", "FLAGGED_REVIEW", "UNAVAILABLE_DOCUMENTED", "FLAGGED_MANUALLY_CHECKED", "AUTO_VERIFIED_NO_FLAGS", "MANUALLY_VERIFIED"] else 1)[0]))
    cs.round(2).to_csv(QA / "qa_company_summary.csv", encoding="utf-8-sig")

    # ---- year coverage / field missing -----------------------------------------------
    fields = [c for c in pd.read_csv(EXT / "coverage_by_field.csv").iloc[:, 0]]
    ready = w2[w2.status == "READY"]
    yc = ready.groupby("financial_year").agg(reports=("status", "size"), complete_core=("extraction_status", lambda s: (s == "COMPLETE_CORE").sum()),
                                             partial=("extraction_status", lambda s: (s == "PARTIAL").sum()),
                                             poor=("extraction_status", lambda s: (s == "POOR").sum()),
                                             avg_core_fields=("core_fields_found", "mean"))
    yc["unavailable_company_years"] = w2[w2.status != "READY"].groupby("financial_year").size()
    yc.fillna(0).round(2).to_csv(QA / "qa_year_coverage.csv", encoding="utf-8-sig")
    fm = pd.DataFrame({"missing": ready[fields].isna().sum(), "of": len(ready)})
    fm["missing_pct"] = (fm.missing / fm["of"] * 100).round(1)
    fm.to_csv(QA / "qa_field_missing.csv", encoding="utf-8-sig")
    by_year = ready.groupby("financial_year")[fields].apply(lambda d: d.isna().sum()).T
    by_year.to_csv(QA / "qa_field_missing_by_year.csv", encoding="utf-8-sig")

    # ---- remaining issues -----------------------------------------------------------------
    issues = []
    for r in w2.itertuples():
        if r.status != "READY":
            issues.append((r.nse_symbol, r.financial_year, "NO_REPORT", r.status, "documented in recovery_log.csv"))
        elif r.core_fields_found <= 2:
            issues.append((r.nse_symbol, r.financial_year, "POOR_EXTRACTION", f"only {r.core_fields_found}/5 core fields", ""))
    for r in fr.itertuples():
        issues.append((r.nse_symbol, r.financial_year, r.flag, r.detail, r.full_flag))
    nf = v[v.verification == "NOT_FOUND_ON_PAGE"]
    for r in nf.itertuples():
        issues.append((r.nse_symbol, r.financial_year, "VALUE_NOT_ON_CITED_PAGE", f"{r.field}={r.value_as_reported} p{r.source_page}", r.source_label))
    pd.DataFrame(issues, columns=["nse_symbol", "financial_year", "issue", "detail", "note"]).to_csv(
        QA / "qa_remaining_issues.csv", index=False, encoding="utf-8-sig")

    # ---- reason for every blank value ---------------------------------------------------------
    bank_like = {"HDFCBANK", "KOTAKBANK", "SBIN", "AXISBANK", "ICICIBANK", "HDFCLIFE", "SBILIFE"}
    reasons = []
    for r in w2.itertuples():
        for f in fields:
            if pd.notna(getattr(r, f)):
                continue
            if r.status != "READY":
                reason = "NO_REPORT_AVAILABLE (see data/raw/download_logs/recovery_log.csv)"
            elif isinstance(r.rejected_values, str) and (f + "=") in r.rejected_values:
                reason = "REJECTED_BY_QA_RULE: " + [x for x in r.rejected_values.split(";") if x.startswith(f + "=")][0]
            elif r.nse_symbol in bank_like and f == "revenue_from_operations":
                reason = "NOT_APPLICABLE: bank/insurer statements print total income, not 'revenue from operations'"
            elif f in ("pat_attributable_to_owners", "equity_attributable_to_owners") and (getattr(r, "basis_PL", None) != "consolidated"):
                reason = "NOT_APPLICABLE_OR_NOT_PRINTED: no owners/minority split on a standalone or unspecified statement"
            else:
                reason = "NOT_FOUND_BY_EXTRACTOR: row missing, differently labelled or on a layout the parser does not read; value may exist in the PDF"
            reasons.append((r.nse_symbol, r.financial_year, f, reason))
    br = pd.DataFrame(reasons, columns=["nse_symbol", "financial_year", "field", "reason"])
    br.to_csv(QA / "qa_blank_value_reasons.csv", index=False, encoding="utf-8-sig")
    br.assign(reason_type=br.reason.str.split(r"[ :(]", n=1).str[0]).groupby(["reason_type"]).size().to_csv(QA / "qa_blank_reason_counts.csv", header=["blank_cells"])

    write_report(w2, v, fr, yc, fm, cs, br, manual)
    vc = w2.verification_status.value_counts()
    txt = ["value check: " + v.verification.value_counts().to_string().replace("\n", "; "), "", vc.to_string()]
    (QA / "qa_summary.txt").write_text("\n".join(txt), encoding="utf-8")
    print("\n".join(txt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
