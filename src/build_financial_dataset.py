"""
Phase 3B - assemble the extraction cache into datasets (no PDF reading here).

Outputs in data/processed/extraction/ :
  financial_data_long.csv        one row per extracted value, with full provenance
  financial_data_wide.csv        one row per company-year (all 250), values in INR crore
  coverage_by_field.csv          how many company-years have each field
  coverage_company_year.csv      company x year matrix of extraction status
Blank = not found. Nothing is guessed. 'DERIVED' values are computed from
extracted lines and labelled as such.

Run:  .venv\\Scripts\\python.exe src\\build_financial_dataset.py
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_financials as ef  # noqa: E402

OUT, CACHE = ef.OUT, ef.CACHE
PER_SHARE_OR_RATIO = {"eps_basic", "eps_diluted", "roe_reported_pct", "book_value_per_share"}
CORE = ["revenue_or_income", "pat", "total_assets", "total_equity_any", "operating_cash_flow"]
WIDE_FIELDS = ["revenue_from_operations", "total_income", "other_income", "finance_costs", "depreciation_amortisation",
               "profit_before_tax", "pat", "pat_attributable_to_owners", "eps_basic", "eps_diluted",
               "total_assets", "total_equity_and_liabilities", "total_equity", "equity_attributable_to_owners",
               "total_liabilities", "total_debt", "cash_and_equivalents", "operating_cash_flow", "closing_cash_cf",
               "roe_reported_pct", "book_value_per_share"]


REPAIR_FIELDS = ["revenue_from_operations", "total_income", "pat", "total_assets", "total_equity", "operating_cash_flow"]


def cross_year_repair(docs):
    """Phase 3B QA. Each annual report prints the current AND the prior year, so FY X appears twice: as the current
    column of report X and as the prior column of report X+1. A row that carries extra numbers can make the
    'last two numbers' rule pick the wrong pair. If another consecutive pair PRINTED ON THE SAME ROW agrees with the
    neighbouring reports (current = next report's prior column; prior = previous report's current), that pair is
    used. Nothing is computed or estimated: only numbers printed on that row are chosen."""
    def cr(v, mult):
        return None if v is None or not mult else v * mult / 1e7

    def close(a, b):
        return a is not None and b is not None and abs(a - b) <= 0.005 * max(1e-9, abs(a), abs(b))

    idx = {(d["nse_symbol"], d["financial_year"]): {x["field"]: x for x in d["fields"] if x["statement"] in ("PL", "BS", "CF")} for d in docs}
    log = []
    for _ in range(2):
        for (sym, fy), fields in idx.items():
            nxt_fy = "FY_%d_%02d" % (int(fy[3:7]) + 1, int(fy[-2:]) + 1)
            prv_fy = "FY_%d_%02d" % (int(fy[3:7]) - 1, int(fy[-2:]) - 1)
            for f in REPAIR_FIELDS:
                x = fields.get(f)
                if not x or not x.get("row_nums") or not x.get("unit_multiplier") or x["value_reported"] is None:
                    continue
                nx, pv = idx.get((sym, nxt_fy), {}).get(f), idx.get((sym, prv_fy), {}).get(f)
                t_next = cr(nx["prior_value"], nx["unit_multiplier"]) if nx and nx.get("unit_multiplier") else None
                t_prev = cr(pv["value_reported"], pv["unit_multiplier"]) if pv and pv.get("unit_multiplier") else None
                if t_next is None and t_prev is None:
                    continue
                m = x["unit_multiplier"]

                def score(c, pr):
                    return int(close(cr(c, m), t_next)) + int(close(cr(pr, m), t_prev) if pr is not None else False)
                nums = x["row_nums"]
                pairs = [(nums[k], nums[k + 1]) for k in range(len(nums) - 1) if nums[k] is not None and nums[k + 1] is not None]
                if x.get("cols_reversed"):
                    pairs = [(b, a) for a, b in pairs]
                ta = fields.get("total_assets")
                anchor = cr(ta["value_reported"], ta["unit_multiplier"]) if ta and ta.get("unit_multiplier") and ta["value_reported"] else None

                def plausible(c):
                    """Agreement between two junk numbers must not win: the figure must be of a believable size
                    next to this report's total assets (equity/PAT/cash flow cannot exceed assets; none can be ~0)."""
                    v = cr(c, m)
                    if anchor is None or v is None:
                        return True
                    if f in ("pat", "operating_cash_flow", "total_equity"):
                        if abs(v) > anchor:
                            return False
                    return abs(v) >= (0.01 if f == "total_equity" else 0.0003) * anchor
                pairs = [p for p in pairs if plausible(p[0])]
                cur_score = score(x["value_reported"], x["prior_value"])
                best = max(pairs, key=lambda p: score(*p), default=None)
                if best and score(*best) > cur_score and score(*best) >= 1:
                    log.append((sym, fy, f, x["value_reported"], best[0]))
                    x["value_reported"], x["prior_value"] = best
                    x["needs_review"] = True
                    x["review_reason"] = (x["review_reason"] + "; " if x["review_reason"] else "") +                         "cross_year_pair_reselected (another pair on the same row agrees with neighbouring reports)"
                    x["method"] = "direct+cross_year_pair"
    return log


def load_long(manifest):
    rows = []
    docs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(CACHE.glob("*.json"))]
    repair_log = cross_year_repair(docs)
    pd.DataFrame(repair_log, columns=["nse_symbol", "financial_year", "field", "old_value_as_reported", "new_value_as_reported"]).to_csv(
        OUT / "qa" / "cross_year_repairs.csv", index=False, encoding="utf-8-sig")
    for d in docs:
        m = manifest[(manifest.nse_symbol == d["nse_symbol"]) & (manifest.financial_year == d["financial_year"])].iloc[0]
        pe = d["meta"].get("period_end_date", "")
        for x in d["fields"]:
            mult = x["unit_multiplier"]
            monetary = x["field"] not in PER_SHARE_OR_RATIO
            val = x["value_reported"]
            inr_cr = (val * mult / 1e7) if (monetary and mult and val is not None) else (val if not monetary else None)
            prior_cr = (x["prior_value"] * mult / 1e7) if (monetary and mult and x["prior_value"] is not None) else (
                x["prior_value"] if not monetary else None)
            rows.append(dict(
                nse_symbol=d["nse_symbol"], company_name=m.company_name, financial_year=d["financial_year"],
                field=x["field"], value_inr_crore_or_native=inr_cr, prior_year_value_converted=prior_cr,
                value_as_reported=val, unit_as_reported=x["unit"], statement=x["statement"],
                statement_basis=x["statement_basis"], period_end_date=pe, publication_date=m.publication_date,
                report_version=m.report_version, source_pdf=d["source_pdf"], source_page=x["source_page"],
                source_label=x["source_label"], extraction_method=x["method"],
                needs_review=x["needs_review"], review_reason=x["review_reason"]))
    return pd.DataFrame(rows)


def build():
    manifest = pd.read_csv(OUT / "source_manifest.csv", dtype=str, keep_default_na=False)
    long = load_long(manifest)
    long.to_csv(OUT / "financial_data_long.csv", index=False, encoding="utf-8-sig")

    val = long.pivot_table(index=["nse_symbol", "financial_year"], columns="field",
                           values="value_inr_crore_or_native", aggfunc="first")
    pri = long.pivot_table(index=["nse_symbol", "financial_year"], columns="field",
                           values="prior_year_value_converted", aggfunc="first")
    rev = long.groupby(["nse_symbol", "financial_year"]).needs_review.any()
    basis = long[long.statement.isin(["PL", "BS", "CF"])].pivot_table(
        index=["nse_symbol", "financial_year"], columns="statement", values="statement_basis", aggfunc="first")
    units = long[long.statement.isin(["PL", "BS", "CF"]) & ~long.field.isin(PER_SHARE_OR_RATIO)].groupby(
        ["nse_symbol", "financial_year"]).unit_as_reported.agg(lambda s: "/".join(sorted(set(s))))
    pe = long.groupby(["nse_symbol", "financial_year"]).period_end_date.first()

    w = manifest.set_index(["nse_symbol", "financial_year"])[
        ["company_name", "source_kind", "report_version", "publication_date", "source_pdf", "status",
         "other_versions_preserved"]].copy()
    w = w.join(pe).join(basis.add_prefix("basis_")).join(units.rename("units_as_reported"))
    # reporting period: 12 months unless a report says otherwise (verified in the report text)
    w["period_months"] = np.where(w.period_end_date.notna(), 12, np.nan)
    w["period_note"] = ""
    nest = ("NESTLEIND", "FY_2023_24")
    if nest in w.index:  # Nestle India changed from Jan-Dec to Apr-Mar: report is "fifteen months ... ended 31st March 2024"
        w.loc[nest, "period_months"] = 15
        w.loc[nest, "period_note"] = "15-month period 1 Jan 2023 - 31 Mar 2024 (transition from calendar year); not comparable with 12-month years"
    # source URL of the PDF (NSE archive URL, or the official company URL for recovered files)
    urls = {}
    main_log = ef.BASE / "data" / "raw" / "download_logs" / "annual_report_download_log.csv"
    rec_log = ef.BASE / "data" / "raw" / "download_logs" / "recovery_log.csv"
    if main_log.exists():
        ml = pd.read_csv(main_log, dtype=str, keep_default_na=False)
        urls.update({r.local_file.replace("\\", "/"): r.source_url for r in ml.itertuples() if r.local_file})
    if rec_log.exists():
        rl = pd.read_csv(rec_log, dtype=str, keep_default_na=False)
        urls.update({r.recovered_file.replace("\\", "/"): r.source_url for r in rl.itertuples() if r.recovered_file})
    w["source_url"] = w.source_pdf.fillna("").str.replace("\\", "/", regex=False).map(urls).fillna("")
    for f in WIDE_FIELDS:
        w[f] = val[f] if f in val else np.nan
    # impossible values (a non-positive total assets / revenue is a misread row) are blanked, never kept or guessed;
    # the raw extracted number stays in financial_data_long.csv and is recorded here.
    w["rejected_values"] = ""
    for f in ("total_assets", "total_equity_and_liabilities", "revenue_from_operations", "total_income"):
        bad = w[f] <= 0
        w.loc[bad, "rejected_values"] += (f + "=" + w.loc[bad, f].round(2).astype(str) + " (non-positive, misread row; blanked);")
        w.loc[bad, f] = np.nan
    # balance-sheet identity: total assets must equal total equity and liabilities. If it still fails after the
    # extractor tried every number printed on the rows, the pair is not trustworthy: both are blanked (not guessed).
    ident = ((w.total_assets - w.total_equity_and_liabilities).abs() / w.total_assets.abs()) > 0.005
    for f in ("total_assets", "total_equity_and_liabilities"):
        w.loc[ident, "rejected_values"] += f + "=" + w.loc[ident, f].round(2).astype(str) + " (balance-sheet identity failed; blanked, manual check needed);"
        w.loc[ident, f] = np.nan
    # a figure that is a tiny fraction of the same report's total assets is a misread row (note number, ratio, page no.)
    for f in ("revenue_from_operations", "total_income", "total_equity", "equity_attributable_to_owners", "operating_cash_flow"):
        tiny = w.total_assets.notna() & w[f].notna() & (w[f].abs() < 0.0003 * w.total_assets.abs())
        w.loc[tiny, "rejected_values"] += f + "=" + w.loc[tiny, f].round(2).astype(str) + " (implausibly small next to total assets; blanked);"
        w.loc[tiny, f] = np.nan
    # a value that is >50x bigger or <1/50 of the company's own median for the other years is a misread row
    for f in ("revenue_from_operations", "total_income", "pat", "total_assets", "total_equity", "total_equity_and_liabilities"):
        for sym, grp in w.groupby(level=0):
            vals = grp[f]
            for idx in vals.index:
                v = vals[idx]
                others = vals.drop(idx).dropna().abs()
                if pd.isna(v) or len(others) < 2:
                    continue
                med = others.median()
                if med > 0 and (abs(v) < med / 50 or abs(v) > med * 50):
                    w.loc[idx, "rejected_values"] += f + "=" + str(round(v, 2)) + " (>50x away from this company's median for other years; misread row; blanked);"
                    w.loc[idx, f] = np.nan
    w = w.join(rev.rename("needs_manual_verification"))

    # --- derived values (clearly labelled) ---------------------------------
    w["operating_profit_derived"] = w.profit_before_tax + w.finance_costs + w.depreciation_amortisation - w.other_income
    w["operating_profit_method"] = np.where(w.operating_profit_derived.notna(),
                                            "DERIVED: PBT + finance costs + depreciation - other income", "")
    w["total_liabilities_source"] = np.where(w.total_liabilities.notna(), "reported", "")
    derive = w.total_liabilities.isna() & w.total_equity_and_liabilities.notna() & w.total_equity.notna()
    w.loc[derive, "total_liabilities"] = (w.total_equity_and_liabilities - w.total_equity)[derive]
    w.loc[derive, "total_liabilities_source"] = "DERIVED: total equity and liabilities - total equity"
    pat_for_roe = w.pat_attributable_to_owners.fillna(w.pat)
    eq_for_roe = w.equity_attributable_to_owners.fillna(w.total_equity)
    w["roe_computed_pct"] = (pat_for_roe / eq_for_roe * 100).round(2)
    w["roe_method"] = np.where(w.roe_computed_pct.notna(),
                               "DERIVED: PAT (owners) / closing equity (owners), not average equity", "")

    # --- QA checks -----------------------------------------------------------
    qa = pd.Series("", index=w.index)
    bal = (w.total_assets - w.total_equity_and_liabilities).abs() / w.total_assets.abs()
    qa += np.where(bal > 0.005, "assets_ne_equity_liabilities;", "")
    qa += np.where(w.pat.abs() > w.total_income.abs().fillna(w.revenue_from_operations.abs()) * 1.0, "pat_gt_revenue;", "")
    qa += np.where((w.total_income.notna() & w.revenue_from_operations.notna() & (w.total_income < w.revenue_from_operations * 0.99)),
                   "total_income_lt_revenue;", "")
    # prior-year column of year N should equal year N-1's current value (restatements can differ)
    prior_flags = pd.Series("", index=w.index)
    for (sym, fy) in w.index:
        prev = (sym, "FY_%d_%02d" % (int(fy[3:7]) - 1, int(fy[-2:]) - 1))
        if prev not in w.index:
            continue
        bad = []
        for f in ("revenue_from_operations", "total_income", "pat", "total_assets", "total_equity"):
            try:
                a, b = pri.loc[(sym, fy), f], w.loc[prev, f]
            except KeyError:
                continue
            if pd.notna(a) and pd.notna(b) and b != 0 and abs(a - b) / abs(b) > 0.02:
                bad.append(f)
        if bad:
            prior_flags[(sym, fy)] = "prior_col_differs_from_previous_year[" + ",".join(bad) + "](restated or misread);"
    # EPS is not comparable across a bonus issue / split: the NEXT report restates this year's EPS
    w["eps_comparability_note"] = ""
    for (sym, fy) in w.index:
        nxt = "FY_%d_%02d" % (int(fy[3:7]) + 1, int(fy[-2:]) + 1)
        if (sym, nxt) in pri.index and "eps_basic" in pri.columns:
            a_, b_ = pri.at[(sym, nxt), "eps_basic"], w.at[(sym, fy), "eps_basic"]
            if pd.notna(a_) and pd.notna(b_) and b_ != 0 and abs(a_ - b_) / abs(b_) > 0.02:
                w.at[(sym, fy), "eps_comparability_note"] = f"EPS as first reported {b_:g}; restated to {a_:g} in the next report (bonus issue / share split / restatement)"
    # statements of one company-year should be on one basis; flag when the cash flow differs from the P&L / balance sheet
    for (sym, fy), r in w.iterrows():
        pairs = [("CF", r.get("basis_CF")), ("PL", r.get("basis_PL")), ("BS", r.get("basis_BS"))]
        known = {k: v for k, v in pairs if v in ("consolidated", "standalone")}
        if len(set(known.values())) > 1:
            qa[(sym, fy)] += "mixed_statement_basis[" + ",".join(f"{k}={v}" for k, v in known.items()) + "];"
    w["qa_flags"] = (qa + prior_flags + w.rejected_values.where(w.rejected_values == "", "value_rejected;")).str.rstrip(";")

    # --- status ---------------------------------------------------------------
    w["revenue_or_income"] = w.total_income.fillna(w.revenue_from_operations)
    w["total_equity_any"] = w.total_equity.fillna(w.equity_attributable_to_owners)
    w["core_fields_found"] = w[CORE].notna().sum(axis=1)
    w["fields_found"] = w[WIDE_FIELDS].notna().sum(axis=1)
    w["missing_fields"] = w.apply(lambda r: ",".join(f for f in WIDE_FIELDS if pd.isna(r[f])) if r.status == "READY" else "", axis=1)
    w["extraction_status"] = np.select(
        [w.status != "READY", w.core_fields_found == 5, w.core_fields_found >= 3, w.core_fields_found >= 1],
        [w.status, "COMPLETE_CORE", "PARTIAL", "POOR"], default="FAILED")
    w = w.drop(columns=["revenue_or_income", "total_equity_any"])
    w.reset_index().to_csv(OUT / "financial_data_wide.csv", index=False, encoding="utf-8-sig")

    # --- coverage ---------------------------------------------------------------
    ready = w[w.status == "READY"]
    cov = pd.DataFrame({"found": ready[WIDE_FIELDS].notna().sum(), "of": len(ready)})
    cov["pct"] = (cov.found / cov["of"] * 100).round(1)
    cov.to_csv(OUT / "coverage_by_field.csv", encoding="utf-8-sig")
    mat = w.reset_index().pivot(index="nse_symbol", columns="financial_year", values="core_fields_found")
    mat.to_csv(OUT / "coverage_company_year.csv", encoding="utf-8-sig")
    return w, cov, mat, long


if __name__ == "__main__":
    w, cov, mat, long = build()
    print(w.extraction_status.value_counts().to_string())
    print("\nfield coverage (of %d company-years):" % (w.status == "READY").sum())
    print(cov.to_string())
    print("\nunits:", w.units_as_reported.value_counts().head(8).to_dict())
    print("basis PL:", w.basis_PL.value_counts().to_dict())
    print("QA flagged:", (w.qa_flags != "").sum())
