"""
Recovery of missing / incomplete annual reports (Phase 3A-recovery).

For every problem item (a SUSPECT_* PDF or a missing company-year found in
data/raw/download_logs/annual_report_download_log.csv) this script
  1. re-fetches the NSE file (NSE sometimes fixes or changes a file),
  2. tries the OFFICIAL candidate URLs listed in CANDIDATES below
     (company investor-relations sites, BSE filing archive),
  3. verifies each download (PDF header + end marker, size vs NSE size,
     every page readable, financial-statement pages present),
  4. saves ONLY verified/improved files into
         data/raw/annual_reports_recovery/<FY>/<SYMBOL>.pdf
     (existing PDFs are never touched), and
  5. writes one row per item to data/raw/download_logs/recovery_log.csv.

Sites that block scripted access (HTTP 403) are NOT worked around; the item is
logged as SOURCE_BLOCKED.

Run:  .venv\\Scripts\\python.exe src\\recover_reports.py
Re-running skips items already recovered (resume-safe).
"""

import sys
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx
import pandas as pd
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import download_annual_reports as dl  # noqa: E402  (re-uses NSE connection helpers)

BASE = dl.BASE_DIR
MAIN_LOG = dl.LOG_FILE
RECOVERY_DIR = BASE / "data" / "raw" / "annual_reports_recovery"
RECOVERY_LOG = BASE / "data" / "raw" / "download_logs" / "recovery_log.csv"

# Official candidate sources found by web search. Only these domains are used.
OFFICIAL_DOMAINS = (
    "ril.com", "larsentoubro.com", "bseindia.com", "nseindia.com",
    "ongcindia.com", "ntpc.co.in", "nestle.in", "jfs.in", "airtel.in",
    "titancompany.in", "cipla.com", "powergrid.in", "coalindia.in",
    # added after the user supplied these official URLs
    "drreddys.com", "bajajfinserv.in", "mahindra.com",
    "max-website20-images.s3.ap-south-1.amazonaws.com",  # Max Healthcare's own file store, linked from maxhealthcare.in/investors
)
# (symbol, financial_year) -> [(url, source_type, required text on first pages)]
CANDIDATES = {
    ("RELIANCE", "FY_2022_23"): [
        ("https://www.ril.com/ar2022-23/RIL-IAR-2023.pdf", "COMPANY_IR", "reliance"),
    ],
    ("LT", "FY_2021_22"): [
        ("https://investors.larsentoubro.com/upload/AnnualRep/FY2022AnnualRepL%26T%20Annual%20Report%202021-22.pdf", "COMPANY_IR", "larsen"),
        ("https://investors.larsentoubro.com/pdf/IR 2022.pdf", "COMPANY_IR", "larsen"),  # integrated report only, no statements (rejected)
    ],
    ("NTPC", "FY_2025_26"): [
        ("https://ntpc.co.in/sites/default/files/annual-report/complete-reports/Annual%20Report%202025-26%20%283%29.pdf", "COMPANY_IR", "ntpc"),
    ],
    ("NESTLEIND", "FY_2025_26"): [
        ("https://www.nestle.in/sites/g/files/pydnoa451/files/2026-06/AnnualReport2025-26andAGMNotice.pdf", "COMPANY_IR", "nestl"),
        # same report as filed on BSE (static filing-archive file; size 19,722,134 bytes equals the size in the NSE file name)
        ("https://www.bseindia.com/xml-data/corpfiling/AttachHis/65cd4ca1-41a5-4526-b920-66b4133a4e5a.pdf", "BSE_FILING", "nestl"),
    ],
    ("M&M", "FY_2024_25"): [
        ("https://www.mahindra.com/sites/default/files/2025-06/MM-Annual-Report-2024-25.pdf", "COMPANY_IR", "mahindra"),
    ],
    ("DRREDDY", "FY_2024_25"): [
        ("https://www.drreddys.com/cms/cms/sites/default/files/2025-06/Integrated%20Annual%20Report%202024-25.pdf", "COMPANY_IR", "reddy"),
    ],
    ("BAJAJFINSV", "FY_2024_25"): [
        ("https://www.bajajfinserv.in/finserv-digital-annual-report-fy25/Bajaj Finserv AR 2024-25.pdf", "COMPANY_IR", "bajaj finserv"),
    ],
    ("MAXHEALTH", "FY_2024_25"): [
        ("https://max-website20-images.s3.ap-south-1.amazonaws.com/FY_2024_25_Integrated_Annual_Report_8ee927b50a_7fdae7a681.pdf", "COMPANY_IR", "max healthcare"),
    ],
    ("ONGC", "FY_2022_23"): [
        ("https://bseindia.com/xml-data/corpfiling/AttachHis/f63f8358-7dfe-45ad-828c-d77e3641bdd1.pdf",
         "BSE_FILING", "ongc"),
    ],
    ("BHARTIARTL", "FY_2025_26"): [
        ("https://assets.airtel.in/static-assets/cms/investor/docs/annual_results_2025_26/Airtel---Annual-Report-2026.pdf",
         "COMPANY_IR", "airtel"),
    ],
    ("TITAN", "FY_2024_25"): [
        ("https://www.titancompany.in/sites/default/files/2025-06/Titan%20AR%202024-25%20AR.pdf", "COMPANY_IR", "titan"),
        ("https://www.titancompany.in/sites/default/files/2025-07/Titan%20AR%202024-25%20%281%29%20%281%29.pdf", "COMPANY_IR", "titan"),
    ],
    ("CIPLA", "FY_2024_25"): [
        ("https://www.cipla.com/sites/default/files/Cipla-AR-2024-25.pdf", "COMPANY_IR", "cipla"),
        ("https://www.cipla.com/sites/default/files/Cipla-Integrated-Report-FY-2024-25-(Double-page)_0.pdf", "COMPANY_IR", "cipla"),
    ],
    ("POWERGRID", "FY_2024_25"): [
        ("https://www.powergrid.in/sites/default/files/annual_reports/Powergrid_Annual_Report_2024-25-1.pdf",
         "COMPANY_IR", "power grid"),
    ],
    ("COALINDIA", "FY_2025_26"): [
        ("https://www.coalindia.in/documents/14501/Annual_Report_2025-26.pdf", "COMPANY_IR", "coal india"),
        ("https://www.coalindia.in/documents/14122/CIL_AR_2025-26.pdf", "COMPANY_IR", "coal india"),
    ],
    ("COALINDIA", "FY_2021_22"): [
        ("https://www.coalindia.in/documents/9842/AR__BRSR_2021-22_Eng.pdf", "COMPANY_IR", "coal india"),
    ],
}
# Final status + explanation for items where the search ended without a verified file.
NOT_AVAILABLE_NOTES = {
    ("JIOFIN", "FY_2021_22"): ("NOT_AVAILABLE_AFTER_SEARCH", "Verified: Jio Financial Services was demerged from Reliance Industries in 2023 and listed in Aug 2023; its first annual report is FY2023-24 (NSE lists no earlier report). jfs.in could not be opened (SSL certificate check fails; verification not disabled)."),
    ("JIOFIN", "FY_2022_23"): ("NOT_AVAILABLE_AFTER_SEARCH", "Verified: no separate listed-company annual report before FY2023-24 (listed Aug 2023). jfs.in could not be opened (SSL certificate check fails; verification not disabled)."),
    ("NESTLEIND", "FY_2021_22"): ("NOT_AVAILABLE_AFTER_SEARCH", "Nestle India reported Jan-Dec (calendar year 2021) before changing to an April-March year; a calendar-year report is NOT an April-March FY2021-22 report, so it is not mapped. nestle.in returns HTTP 403 to scripted access (not worked around); NSE lists no report for this year."),
    ("NESTLEIND", "FY_2022_23"): ("NOT_AVAILABLE_AFTER_SEARCH", "Nestle India reported Jan-Dec (calendar year 2022); that period does not match FY2022-23 (Apr-Mar) so it is not mapped. nestle.in returns HTTP 403 to scripted access (not worked around); NSE lists no report for this year."),
    ("NESTLEIND", "FY_2025_26"): ("SOURCE_BLOCKED", "nestle.in returns HTTP 403 to scripted access (not worked around); no other official PDF found. NSE copy is truncated."),
    ("MAXHEALTH", "FY_2024_25"): ("SOURCE_BLOCKED", "maxhealthcare.in/financials returns HTTP 403 to scripted access (not worked around); company-hosted S3 PDF was tried, see last attempt. NSE copy is truncated."),
    ("DRREDDY", "FY_2024_25"): ("SOURCE_BLOCKED", "User-supplied drreddys.com URL was tried; see last attempt. NSE copy is truncated."),
    ("LT", "FY_2021_22"): ("NOT_AVAILABLE_AFTER_SEARCH", "Neither L&T file verified: 'IR 2022.pdf' (integrated report, no statements) and the user-supplied annual report URL."),
    ("BAJAJFINSV", "FY_2024_25"): ("NOT_AVAILABLE_AFTER_SEARCH", "User-supplied bajajfinserv.in full-report PDF was tried, see last attempt. NSE copy is truncated."),
    ("M&M", "FY_2024_25"): ("NOT_AVAILABLE_AFTER_SEARCH", "mahindra.com/annual-report-FY2025 is a flip-book web edition; no PDF download link in the page or in search results. NSE copy is truncated."),
    ("NTPC", "FY_2025_26"): ("SOURCE_BLOCKED", "ntpc.co.in/investors/annual-reports sits behind a bot-protection captcha (redirects to validate.perfdrive.com); not worked around. Page lists a 26.74 MB report that must be downloaded manually. NSE copy is truncated."),
    ("APOLLOHOSP", "FY_2025_26"): ("RECOVERY_NOT_NEEDED", "Only the REVISED report (#2) is truncated; the original report (#1) is complete and verified. Use #1."),
}
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/pdf,*/*",
}
COLUMNS = [
    "nse_symbol", "company_name", "financial_year", "issue", "report_type",
    "original_file", "source_type", "source_url", "recovered_file",
    "file_size_bytes", "expected_size_bytes", "pdf_pages", "unreadable_pages",
    "has_end_marker", "has_balance_sheet", "has_cash_flow", "has_profit_loss",
    "integrity_check", "download_date", "recovery_status", "notes",
]


def verify_pdf(path, expected_size=None):
    """Size, header, end marker, readability of every page, statements present."""
    path = Path(path)
    info = dict(file_size_bytes=path.stat().st_size, expected_size_bytes=expected_size or "",
                pdf_pages="", unreadable_pages="", has_end_marker=dl.has_eof_marker(path),
                has_balance_sheet=False, has_cash_flow=False, has_profit_loss=False)
    if not dl.is_valid_pdf(path):
        info["integrity_check"] = "INVALID_NOT_PDF"
        return info
    bad, bs, cf, pl, first = 0, False, False, False, ""
    try:
        with pymupdf.open(path) as doc:
            info["pdf_pages"] = doc.page_count
            for i, page in enumerate(doc):
                try:
                    t = page.get_text().lower()
                except Exception:
                    bad += 1
                    continue
                if i < 40:
                    first += t
                bs = bs or ("total assets" in t and "equity and liabilities" in t) or ("balance sheet" in t and "total assets" in t)
                # NBFC/insurer layout: a page TITLED "(Consolidated|Standalone) Balance Sheet" listing assets/liabilities
                # (the balance sheet may continue on the next page, so no 'total assets' row is required)
                bs = bs or ("balance sheet" in t[:120] and ("assets" in t or "liabilities" in t)
                            and "notes to" not in t[:120] and "auditor" not in t[:120])
                cf = cf or (("cash flow" in t or "cash flows" in t) and "operating activities" in t)
                pl = pl or (("statement of profit and loss" in t or "profit and loss account" in t)
                            and ("total income" in t or "revenue from operations" in t
                                 or "total revenue" in t or "net sales" in t or "earnings per" in t))
    except Exception as error:
        info["integrity_check"] = f"UNREADABLE: {type(error).__name__}"
        return info
    info.update(unreadable_pages=bad, has_balance_sheet=bs, has_cash_flow=cf, has_profit_loss=pl, _first=first)
    size_ok = (not expected_size) or int(expected_size) == info["file_size_bytes"]
    if info["pdf_pages"] == 0:
        info["integrity_check"] = "UNREADABLE_NO_PAGES"
    elif expected_size and not size_ok:
        info["integrity_check"] = dl.SUSPECT_SIZE
    elif bad or not (bs and cf and pl):
        info["integrity_check"] = "SUSPECT_PAGES_OR_STATEMENTS_MISSING"
    elif not info["has_end_marker"]:
        info["integrity_check"] = dl.SUSPECT_EOF
    else:
        info["integrity_check"] = dl.OK_SIZE if expected_size else dl.OK_EOF
    return info


def fetch(url, folder):
    """Plain download of an official URL. 403/blocked -> raises, never evaded."""
    host = urlparse(url).netloc.lower()
    if not any(host == d or host.endswith("." + d) for d in OFFICIAL_DOMAINS):
        raise ValueError(f"Not an approved official domain: {host}")
    safe = url.replace(" ", "%20")
    out = Path(folder) / "candidate.pdf"
    with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=120) as client:
        with client.stream("GET", safe) as r:
            r.raise_for_status()
            with open(out, "wb") as fh:
                for chunk in r.iter_bytes(1 << 20):
                    fh.write(chunk)
    return out


def main():
    dl.setup_logging()
    log = pd.read_csv(MAIN_LOG, dtype=str, keep_default_na=False)
    names = log.drop_duplicates("nse_symbol").set_index("nse_symbol")["company_name"].to_dict()

    # ---- build the work list ------------------------------------------------
    items = []
    for _, r in log[log.integrity_check.str.startswith("SUSPECT")].iterrows():
        items.append(dict(sym=r.nse_symbol, fy=r.financial_year, issue=r.integrity_check,
                          original=r.local_file, nse_url=r.source_url, expected=r.expected_size_bytes,
                          rtype=("Revised" if r.submission_type == "Revised" else "Annual Report")))
    for _, r in log[log.status.isin(["NOT_FOUND", "UNAVAILABLE_ON_NSE"])].iterrows():
        items.append(dict(sym=r.nse_symbol, fy=r.financial_year, issue="MISSING_" + r.status,
                          original="", nse_url=r.source_url, expected="", rtype="Annual Report"))

    done = pd.read_csv(RECOVERY_LOG, dtype=str, keep_default_na=False) if RECOVERY_LOG.exists() else pd.DataFrame(columns=COLUMNS)
    final_ok = set(zip(done[done.recovery_status == "RECOVERED_VERIFIED"].nse_symbol,
                       done[done.recovery_status == "RECOVERED_VERIFIED"].financial_year))
    rows = [r for r in done.to_dict("records")]
    conn = dl.NSEConnection()
    try:
        for it in items:
            key = (it["sym"], it["fy"])
            if key in final_ok:
                dl.logger.info("SKIP (already recovered): %s %s", *key)
                continue
            dl.logger.info("RECOVER %s %s (%s)", it["sym"], it["fy"], it["issue"])
            row = {c: "" for c in COLUMNS}
            row.update(nse_symbol=it["sym"], company_name=names.get(it["sym"], ""), financial_year=it["fy"],
                       issue=it["issue"], report_type=it["rtype"], original_file=it["original"],
                       download_date=date.today().isoformat())
            attempts = []
            # 1) NSE re-fetch (only for items NSE actually lists)
            if it["nse_url"]:
                attempts.append((it["nse_url"], "NSE_RETRY", None))
            attempts += CANDIDATES.get(key, [])
            best = None
            for url, stype, must_have in attempts:
                try:
                    with tempfile.TemporaryDirectory(prefix="recover_", ignore_cleanup_errors=True) as tmp:
                        if stype == "NSE_RETRY":
                            # same download routine as the main downloader (handles PDFs served under .zip names)
                            got = Path(tmp) / "nse_retry.pdf"
                            dl.call_with_session_restart(
                                conn, lambda nse: dl.download_report(nse, url, got), "NSE retry")
                            exp = dl.expected_size_from_url(url)
                        else:
                            got, exp = fetch(url, tmp), None
                        v = verify_pdf(got, exp)
                        if must_have and must_have not in v.get("_first", ""):
                            v["integrity_check"] = "WRONG_DOCUMENT"
                        better = v["integrity_check"].startswith("OK")
                        # NSE retry must also differ from / beat the original copy
                        if better and stype == "NSE_RETRY" and it["original"]:
                            orig_size = (BASE / it["original"]).stat().st_size
                            better = v["file_size_bytes"] > orig_size
                        row.update(source_type=stype, source_url=url, **{k: v.get(k, "") for k in (
                            "file_size_bytes", "expected_size_bytes", "pdf_pages", "unreadable_pages",
                            "has_end_marker", "has_balance_sheet", "has_cash_flow", "has_profit_loss",
                            "integrity_check")})
                        if better:
                            dest = RECOVERY_DIR / it["fy"] / (dl.clean_filename(it["sym"]) + ".pdf")
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            if dest.exists():
                                raise FileExistsError(dest)
                            part = dest.with_name(dest.name + ".part")
                            part.write_bytes(Path(got).read_bytes())
                            dl.replace_with_retry(part, dest)
                            row.update(recovered_file=dl.relative_path(dest), recovery_status="RECOVERED_VERIFIED",
                                       notes=f"Verified via {stype}.")
                            best = row
                            break
                        row.update(recovery_status="STILL_INCOMPLETE" if it["original"] else "NOT_AVAILABLE_AFTER_SEARCH",
                                   notes=f"{stype}: {v['integrity_check']}")
                except httpx.HTTPStatusError as e:
                    code = e.response.status_code
                    row.update(source_type=stype, source_url=url,
                               recovery_status="SOURCE_BLOCKED" if code in (401, 403) else "NOT_AVAILABLE_AFTER_SEARCH",
                               notes=f"{stype}: HTTP {code}")
                except Exception as e:
                    row.update(source_type=stype, source_url=url,
                               recovery_status="STILL_INCOMPLETE" if it["original"] else "NOT_AVAILABLE_AFTER_SEARCH",
                               notes=f"{stype}: {type(e).__name__}: {e}")
            if best is None and not row["recovery_status"]:
                row.update(recovery_status="NOT_AVAILABLE_AFTER_SEARCH")
            if best is None and key in NOT_AVAILABLE_NOTES:
                status, note = NOT_AVAILABLE_NOTES[key]
                row.update(recovery_status=status, notes=(note + " Last attempt: " + row["notes"]).strip() if row["notes"] else note)
            rows = [r for r in rows if (r["nse_symbol"], r["financial_year"]) != key] + [row]
            pd.DataFrame(rows).reindex(columns=COLUMNS).to_csv(RECOVERY_LOG, index=False, encoding="utf-8-sig")
            dl.logger.info("  -> %s | %s", row["recovery_status"], row["notes"][:100])
    finally:
        conn.close()
    out = pd.DataFrame(rows)
    dl.logger.info("RECOVERY SUMMARY:\n%s", out.recovery_status.value_counts().to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
