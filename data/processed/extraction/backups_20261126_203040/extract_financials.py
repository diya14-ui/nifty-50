"""
Phase 3B - automated extraction of annual financial data from the clean PDFs.

WHAT IT DOES
  1. build_manifest(): picks ONE clean source PDF per company-year
       - only files whose integrity_check is OK_* (never SUSPECT_* files),
       - recovered files (recovery_log.csv, RECOVERED_VERIFIED) when the
         original was missing/incomplete,
       - several reports in a year -> the LATEST valid one (both are kept on disk).
  2. extract_pdf(): finds the Balance Sheet, Profit & Loss and Cash Flow pages,
     prefers CONSOLIDATED statements (falls back to standalone, and says so),
     reads the "current year" column of each line item and records
     value, unit, page number, basis and a review flag.
  3. build_outputs(): writes tidy + wide CSVs into data/processed/extraction/.

RULES: nothing is guessed. A field that is not found stays blank. Values that
are computed (not read from a line) are marked 'DERIVED'. Every value carries
its source PDF + page so it can be checked by hand.

Run:   .venv\\Scripts\\python.exe src\\extract_financials.py            (all)
       .venv\\Scripts\\python.exe src\\extract_financials.py --only TCS   (one company)
Resume-safe: finished reports are cached in data/processed/extraction/cache/.
"""

import argparse
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import pymupdf

BASE = Path(__file__).resolve().parent.parent
MAIN_LOG = BASE / "data" / "raw" / "download_logs" / "annual_report_download_log.csv"
RECOVERY_LOG = BASE / "data" / "raw" / "download_logs" / "recovery_log.csv"
OUT = BASE / "data" / "processed" / "extraction"
CACHE = OUT / "cache"
EXTRACTOR_VERSION = "1.1"   # 1.1: NBFC/insurer layouts (balance sheet or cash flow split over several pages, unlabelled "Total" rows)

MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
UNIT_MULT = {  # multiplier to ONE RUPEE
    "crore": 1e7, "crores": 1e7, "cr": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
    "million": 1e6, "millions": 1e6, "mn": 1e6, "billion": 1e9, "billions": 1e9, "bn": 1e9,
    "thousand": 1e3, "thousands": 1e3,
}

# ---------------------------------------------------------------------------
# 1. MANIFEST - which PDF do we extract for each company-year?
# ---------------------------------------------------------------------------

def build_manifest():
    log = pd.read_csv(MAIN_LOG, dtype=str, keep_default_na=False)
    rec = pd.read_csv(RECOVERY_LOG, dtype=str, keep_default_na=False)
    rec = rec[rec.recovery_status == "RECOVERED_VERIFIED"]
    rows = []
    for (sym, fy), g in log.groupby(["nse_symbol", "financial_year"]):
        g = g.copy()
        g["rn"] = g.report_number.astype(int)
        clean = g[(g.local_file != "") & g.integrity_check.str.startswith("OK")].sort_values("rn")
        r = rec[(rec.nse_symbol == sym) & (rec.financial_year == fy)]
        if len(clean):
            pick = clean.iloc[-1]                       # latest valid version
            others = [f"{x.local_file} ({x.submission_type or 'original'})" for _, x in g[g.local_file != ""].iterrows()
                      if x.local_file != pick.local_file]
            rows.append(dict(nse_symbol=sym, company_name=pick.company_name, financial_year=fy,
                             source_pdf=pick.local_file, source_kind="NSE_ANNUAL_REPORTS",
                             report_version=("Revised" if pick.submission_type == "Revised" else
                                             ("Original" if len(clean) == 1 and not len(others) else "Latest valid")),
                             publication_date=pick.publication_date, integrity_check=pick.integrity_check,
                             other_versions_preserved="; ".join(others), status="READY"))
        elif len(r):
            x = r.iloc[0]
            rows.append(dict(nse_symbol=sym, company_name=x.company_name, financial_year=fy,
                             source_pdf=x.recovered_file, source_kind="RECOVERED_" + x.source_type,
                             report_version="Recovered", publication_date="", integrity_check=x.integrity_check,
                             other_versions_preserved="; ".join(g[g.local_file != ""].local_file), status="READY"))
        else:
            reason = "NO_CLEAN_PDF (missing)" if not (g.local_file != "").any() else "NO_CLEAN_PDF (only truncated copy)"
            rows.append(dict(nse_symbol=sym, company_name=g.iloc[0].company_name, financial_year=fy,
                             source_pdf="", source_kind="", report_version="", publication_date="",
                             integrity_check="", other_versions_preserved="", status=reason))
    m = pd.DataFrame(rows).sort_values(["nse_symbol", "financial_year"]).reset_index(drop=True)
    OUT.mkdir(parents=True, exist_ok=True)
    m.to_csv(OUT / "source_manifest.csv", index=False, encoding="utf-8-sig")
    return m


# ---------------------------------------------------------------------------
# 2. PAGE UNDERSTANDING
# ---------------------------------------------------------------------------

NUM_TOKEN = re.compile(r"^[\(\-−–]?\d[\d,]*(\.\d+)?\)?%?$")
DASH_TOKEN = re.compile(r"^[\-–—]+$")
NUM_COUNT = re.compile(r"\b\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\b|\b\d+\.\d{2}\b")
TITLE = {
    "BS": re.compile(r"balance\s*sheet|statement of financial position"),
    "PL": re.compile(r"profit\s*(and|&)\s*loss|statement of (consolidated )?income|statement of operations"),
    "CF": re.compile(r"cash\s*flows?\s*statement|statements? of (consolidated )?cash\s*flows?|cash\s*flow\s*statement"),
}
KEY = {
    "BS": re.compile(r"total assets|total equity and liabilities|total liabilities and equity|capital and liabilities|sources of funds"),
    "PL": re.compile(r"total income|total revenue|revenue from operations|interest earned|profit for the (year|period)|net profit|earnings per"),
    "CF": re.compile(r"net cash|operating activities"),
}


def parse_num(tok):
    t = tok.strip().replace("−", "-").replace("–", "-")
    neg = t.startswith("(") or t.startswith("-")
    t = t.strip("()-%").replace(",", "")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def norm_label(s):
    s = s.lower().replace("’", "'").replace("‘", "'")
    s = re.sub(r"[:;*]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -.,")
    s = re.sub(r"\s+\d+(\([a-z]+\))?(\s*(&|and)\s*\d+(\([a-z]+\))?)*$", "", s)   # trailing note refs
    # serial prefixes: 'i ', 'iii ', 'a ', '(1) ', '2. ', 'ix ' ...
    for _ in range(3):
        s2 = re.sub(r"^\(?(?:[ivxlc]{1,5}|[a-z]|\d{1,2})[\).]?\s+", "", s)
        if s2 == s:
            break
        s = s2
    # trailing enumerations / unclosed brackets: '(i+ii)', '(vii', '(a to h)', '(v-vi)'
    s = re.sub(r"\s*\((?:[ivxlc]+|[a-z]|\d+)(?:\s*(?:[-+&,]|to)\s*(?:[ivxlc]+|[a-z]|\d+))*\)?\s*$", "", s)
    s = re.sub(r"\s*\([^)]*$", "", s)
    return s.strip(" -.,")


def page_rows_halves(page):
    """Rows read separately from the left and right half of the page (side-by-side statements)."""
    r = page.rect
    mid = (r.x0 + r.x1) / 2
    rows = []
    for clip in (pymupdf.Rect(r.x0, r.y0, mid, r.y1), pymupdf.Rect(mid, r.y0, r.x1, r.y1)):
        rows += page_rows(page, clip)
    return rows


def page_rows(page, clip=None):
    """Rebuild table rows from word positions: (label, [numbers or None...])."""
    words = page.get_text("words", clip=clip)
    words.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines, cur, cy = [], [], None
    for w in words:
        y = (w[1] + w[3]) / 2
        if cy is None or abs(y - cy) <= 3.2:
            cur.append(w)
            cy = y if cy is None else (cy + y) / 2
        else:
            lines.append(cur); cur, cy = [w], y
    if cur:
        lines.append(cur)
    rows, pending = [], ""
    for ln in lines:
        ln.sort(key=lambda w: w[0])
        toks = [w[4] for w in ln]
        label_toks, nums, seen_num = [], [], False
        for t in toks:
            if NUM_TOKEN.match(t):
                seen_num = True; nums.append(parse_num(t))
            elif DASH_TOKEN.match(t) and (seen_num or label_toks):
                seen_num = True; nums.append(None)
            elif not seen_num:
                label_toks.append(t)
        label = norm_label(" ".join(label_toks))
        if nums and not label and pending:
            label = norm_label(pending)
        elif (nums and label and pending and re.match(r"^[a-z(]", label) and len(pending) < 80
              and re.search(r"(\b(of|and|to|for|on|in|from|the|with|by|than|against|at|or)|[,(/&-])\s*$", pending.lower())):
            label = norm_label(pending + " " + label)      # a wrapped label, not a section heading
        if not nums:
            pending = " ".join(label_toks)
        else:
            pending = ""
        rows.append((label, nums))
    return rows


UNIT_WORDS = r"(crores?|lakhs?|lacs?|millions?|billions?|thousands?|mn|bn|cr)"
# '(` crore)', '(H crore)' (rupee sign mis-encoded by the PDF font), '(Rs. in million)', '(INR in crore)'
UNIT_PAREN = re.compile(r"\(\s*[^\s\w)]{0,3}\s*\w{0,4}\.?\s*(?:in\s+)?" + UNIT_WORDS + r"\s*\)", re.I)
UNIT_PLAIN = re.compile(r"(?:₹|\brs\.?|\binr|\brupees|`|\bin)\s*" + UNIT_WORDS + r"\b", re.I)
# rupee sign mis-encoded as a letter/symbol with no brackets, e.g. 'v crore', '` crore'
UNIT_LOOSE = re.compile(r"(?<![A-Za-z])[^\w\s]?[A-Za-z]?\s?(?:in\s+)?" + UNIT_WORDS + r"\b(?!\s+(?:shares|rupees|of))", re.I)
# thousands: "` in '000s", "(000s omitted)", "(` '000)"
UNIT_THOUSAND = re.compile(r"000s?\s*omitted|(?:in\s+|[`₹(]\s*)\S?000s?\b|’000|'000", re.I)


def detect_unit(text):
    for chunk in (text[:1800], text):
        for pat in (UNIT_PAREN, UNIT_PLAIN):
            m = pat.search(chunk)
            if m:
                u = m.group(1).lower()
                return u, UNIT_MULT[u]
    for chunk in (text[:1800], text[:6000]):
        if UNIT_THOUSAND.search(chunk):
            return "thousand", 1e3
        m = UNIT_LOOSE.search(chunk)
        if m:
            u = m.group(1).lower()
            return u, UNIT_MULT[u]
    return "unknown", None


def detect_period_end(text, end_year):
    head = text[:2500]
    pats = [
        rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTHS})\s*,?\s*(\d{{4}})",
        rf"({MONTHS})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(\d{{4}})",
    ]
    for i, p in enumerate(pats):
        for m in re.finditer(p, head, re.I):
            d, mo, y = (m.group(1), m.group(2), m.group(3)) if i == 0 else (m.group(2), m.group(1), m.group(3))
            if y == str(end_year) and mo.lower() == "march":
                return f"{y}-03-{int(d):02d}"
    return ""


def year_order_reversed(text, end_year):
    """
    True if the PRIOR year's column comes before the current year's. Only
    date-like headings count ('March 31, 2022', '31 March 2022', bare '2022'),
    never running headers such as 'Annual Report 2021-22'.
    """
    h = text[:3000]
    years = []
    for m in re.finditer(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{MONTHS})[\s,]*(\d{{4}})|(?:{MONTHS})\s+\d{{1,2}}(?:st|nd|rd|th)?[\s,]*(\d{{4}})", h, re.I):
        years.append(int(next(g for g in m.groups() if g)))
    if len(set(years)) < 2:
        years = [int(y) for y in re.findall(r"(?<![-/\d])(20\d\d)(?![-/\d])", h)]
    distinct = []
    for y in years:
        if y in (end_year, end_year - 1) and y not in distinct:
            distinct.append(y)
    return len(distinct) == 2 and distinct[0] == end_year - 1


def pick_values(nums, reversed_cols):
    """Return (current, prior, note). Last two numbers are the year columns."""
    vals = list(nums)
    if len(vals) >= 3:
        cur, pri = vals[-2], vals[-1]
        note = ""
    elif len(vals) == 2:
        cur, pri, note = vals[0], vals[1], ""
    elif len(vals) == 1:
        cur, pri, note = vals[0], None, "single_value_column"
    else:
        return None, None, "no_numbers"
    if reversed_cols and len(vals) >= 2:
        cur, pri = pri, cur
    return cur, pri, note


def classify_pages(doc, nbfc=False):
    """Find candidate statement pages -> {(kind): [(page_index, basis, numeric_count)]}"""
    cands = {"BS": [], "PL": [], "CF": []}
    texts = []
    for i, page in enumerate(doc):
        try:
            t = page.get_text()
        except Exception:
            t = ""
        texts.append(t)
        low = t.lower()
        if len(low) < 400:
            continue
        head = re.sub(r"\s+", " ", low[:700])
        if nbfc and re.match(r"\s*notes?\b", head):      # 'Notes to ... financial statements' pages (e.g. summarised SUBSIDIARY statements) are never the primary statement
            continue
        nnum = len(NUM_COUNT.findall(t))
        if nnum < 15:
            continue
        # Score = how many statement-specific line items the page contains. Real statements
        # score high; MD&A summary tables and index pages score low.
        score = {k: sum(bool(re.search(p, low)) for p in KEYWORDS[k]) for k in KEYWORDS}
        content = {   # signatures for reports that print no statement title on the page
            "BS": "total assets" in low and score["BS"] >= 4,
            "PL": score["PL"] >= 5 and "profit before" in low,
            "CF": score["CF"] >= 4 and "operating activities" in low,
        }
        for kind in ("BS", "PL", "CF"):
            titled = bool(TITLE[kind].search(head) and KEY[kind].search(low))
            # statements printed over several pages (NBFC / insurer): a titled page holds only part of the line items
            split_ok = nbfc and bool(TITLE[kind].search(head[:150])) and ((kind == "BS" and ("financial assets" in low or "liabilities and equity" in low) and score[kind] >= 1)
                                   or (kind == "CF" and "operating activities" in low and score[kind] >= 1))
            if (titled and score[kind] >= 3) or content[kind] or split_ok:
                c, s = head.find("consolidated"), head.find("standalone")
                if c != -1 or s != -1:
                    basis = "consolidated" if c != -1 and (s == -1 or c < s) else "standalone"
                else:
                    basis = "unspecified"
                cands[kind].append((i, basis, score[kind] * 1000 + min(nnum, 400), titled))
    return cands, texts


KEYWORDS = {
    "BS": [r"total assets", r"total equity|shareholders.? funds|net worth", r"total liabilities|equity and liabilities|capital and liabilities",
           r"non-current assets|fixed assets|property, plant", r"current assets|investments", r"equity share capital|share capital",
           r"other equity|reserves and surplus|reserves"],
    "PL": [r"total expenses|total expenditure", r"profit before .*tax|profit before tax", r"earnings per|basic", r"total income|revenue from operations|interest earned",
           r"tax expense|current tax", r"other comprehensive income", r"finance costs?|interest expended", r"employee benefit|depreciation"],
    "CF": [r"operating activities", r"investing activities", r"financing activities", r"net cash",
           r"cash and cash equivalents at the end|closing balance|end of the (year|period)"],
}


# --- field patterns (matched against the normalised row label) -------------
P = {
    "revenue_from_operations": re.compile(r"^(total )?(net )?revenue from operations|^income from operations|^total operating income|^net sales"),
    "total_income": re.compile(r"^total income|^total revenue$|^total revenue \(|^income \(total\)"),
    "other_income": re.compile(r"^other income"),
    "finance_costs": re.compile(r"^finance costs?|^interest expended"),
    "depreciation_amortisation": re.compile(r"^depreciation"),
    "profit_before_tax": re.compile(r"^(net )?profit.*before.*tax|^profit/\(loss\) before.*tax"),
    "pat": re.compile(r"^(net )?profit( / \(loss\)| /\(loss\)|/\(loss\)| after tax)?( for the (year|period)( \(.*\))?)?$|^profit (after|for)( the)? (tax|year|period)|^net profit( after tax)?( for the (year|period))?$|^(net )?profit/\(loss\) for the (year|period)|^profit after tax"),
    "pat_attributable_to_owners": re.compile(r"(owners|shareholders|equity holders) of the (company|parent|holding)|attributable to (the )?(owners|equity holders|shareholders)"),
    "eps_basic": re.compile(r"basic"),
    "eps_diluted": re.compile(r"diluted"),
    "total_assets": re.compile(r"^total assets$|^total assets \("),
    "total_equity_and_liabilities": re.compile(r"^total equity (and|&) liabilities|^total liabilities (and|&) equity|^total capital and liabilities|^total equity,? (and )?liabilities"),
    "total_equity": re.compile(r"^total equity$|^total equity \(|^total shareholders'? ?(funds|equity)|^net worth$|^shareholders'? funds$|^total equity and reserves"),
    "equity_attributable_to_owners": re.compile(r"^(total )?equity attributable to (the )?(owners|equity holders|shareholders)|^equity attributable to"),
    "total_liabilities": re.compile(r"^total liabilities$"),
    "cash_and_equivalents": re.compile(r"^cash and cash equivalents"),
    "operating_cash_flow": re.compile(r"^net cash.*operat|^cash (flows?|generated) from operating activities|^net cash (inflow|outflow).*operating"),
    "closing_cash_cf": re.compile(r"^cash and cash equivalents at the end|^cash and cash equivalents.*end of (the )?(year|period)|^closing (balance|cash)"),
}
DEBT_ROW = re.compile(r"^((non[- ]?current|current|long[- ]term|short[- ]term) )?borrowings?( \(.*\))?$|^current maturities of (long[- ]term )?(debt|borrowings)|^debt securities$|^subordinated liabilities$|^(long|short)[- ]term borrowings")
PL_FIELDS = ["revenue_from_operations", "total_income", "other_income", "finance_costs", "depreciation_amortisation",
             "profit_before_tax", "pat", "eps_basic", "eps_diluted"]
BS_FIELDS = ["total_assets", "total_equity_and_liabilities", "total_equity", "equity_attributable_to_owners",
             "total_liabilities", "cash_and_equivalents"]
CF_FIELDS = ["operating_cash_flow", "closing_cash_cf"]


# Companies whose statements are printed over several pages with unlabelled 'Total' rows (NBFC / insurer holding
# company) and whose Notes contain summarised SUBSIDIARY statements. The extra rules are tested on these only,
# because applying them to every report changed other companies' values (some for the worse).
NBFC_LAYOUT_SYMBOLS = {"BAJAJFINSV"}
# Reports whose statement pages print a second table (profit attribution) beside the P&L: a full-width row then
# holds 5+ numbers and the 'last two' belong to the side table. Those rows are skipped; half-page parsing reads them.
SIDE_TABLE_REPORTS = {("NTPC", "FY_2024_25"), ("NTPC", "FY_2025_26")} | {("M&M", f"FY_{y}_{str(y+1)[2:]}") for y in range(2021, 2026)}


def extract_pdf(pdf_path, symbol, fy, end_year):
    out = {"fields": [], "meta": {}, "errors": []}
    try:
        doc = pymupdf.open(pdf_path)
    except Exception as e:
        out["errors"].append(f"open_failed: {e}")
        return out
    out["meta"]["pages"] = doc.page_count
    nbfc_mode = symbol in NBFC_LAYOUT_SYMBOLS
    side_table = (symbol, fy) in SIDE_TABLE_REPORTS
    cands, texts = classify_pages(doc, nbfc=nbfc_mode)
    out["meta"]["candidates"] = {k: [(i + 1, b, t) for i, b, _, t in v][:12] for k, v in cands.items()}

    def best(kind, basis):
        c = [x for x in cands[kind] if x[1] == basis]
        titled = [x for x in c if x[3]]          # pages that carry the statement title win over
        c = titled or c                          # content-only look-alikes (Board's-report tables)
        if nbfc_mode and c:                      # primary statements come before the Notes (which hold subsidiary tables)
            return min(c, key=lambda x: x[0])
        return max(c, key=lambda x: x[2]) if c else None

    # basis: consolidated if the three core statements exist consolidated, else standalone/unspecified
    basis_for = {}
    # Primary basis: CONSOLIDATED when the P&L and at least one of BS/CF exist consolidated.
    cons_ok = bool(best("PL", "consolidated") and (best("BS", "consolidated") or best("CF", "consolidated")))
    order = ["consolidated", "standalone", "unspecified"] if cons_ok else ["standalone", "unspecified", "consolidated"]
    for kind in ("BS", "PL", "CF"):
        pick = None
        for b in order:
            pick = best(kind, b)
            if pick:
                break
        basis_for[kind] = pick
    out["meta"]["primary_basis"] = order[0] if cons_ok else "standalone/unspecified"
    out["meta"]["basis_consolidated_available"] = cons_ok

    def add(field, kind, pg, basis, label, cur, pri, note, unit, mult, method="direct", review=""):
        if cons_ok and basis != "consolidated" and kind != "RATIO":
            review = (review + "; " if review else "") + "basis_mismatch: consolidated statement of this type not found, used " + basis
        out["fields"].append(dict(
            field=field, statement=kind, statement_basis=basis, source_page=pg + 1, source_label=label,
            value_reported=cur, prior_value=pri, unit=unit, unit_multiplier=mult, method=method,
            needs_review=bool(review or note), review_reason="; ".join(x for x in (review, note) if x),
            period_end_date=out["meta"].get("period_end_date", "")))

    debt_parts = []
    for kind in ("BS", "PL", "CF"):
        pick = basis_for[kind]
        if not pick:
            continue
        pi, basis = pick[0], pick[1]
        text = texts[pi]
        unit, mult = detect_unit(text)
        rev = year_order_reversed(text, end_year)
        pe = detect_period_end(text, end_year)
        if pe and not out["meta"].get("period_end_date"):
            out["meta"]["period_end_date"] = pe
        def neighbour_ok(j, kind=kind):
            """A neighbouring page may continue the statement unless it opens a DIFFERENT statement."""
            if j < 0 or j >= doc.page_count:
                return False
            h = re.sub(r"\s+", " ", texts[j].lower()[:500])
            return not any(TITLE[k].search(h) for k in TITLE if k != kind)

        pages = [pi] + [j for j in (pi + 1, pi - 1) if neighbour_ok(j)]   # chosen, next, previous
        fields = {"BS": BS_FIELDS, "PL": PL_FIELDS, "CF": CF_FIELDS}[kind]
        found = set()
        debt_seen = set()

        def rows_stream(pages=pages, found=found, fields=fields):
            for pg_ in pages:
                for lab, nm in page_rows(doc[pg_]):
                    if side_table and len(nm) >= 5:
                        continue
                    yield pg_, lab, nm
            if side_table or not all(f in found for f in fields):          # side-by-side layouts: read each half page
                for pg_ in pages:
                    for lab, nm in page_rows_halves(doc[pg_]):
                        yield pg_, lab, nm

        for pg, label, nums in rows_stream():
            if True:
                if not nums or not label:
                    continue
                for f in fields:
                    if f in found or not P[f].search(label):
                        continue
                    if f in ("eps_basic", "eps_diluted") and kind != "PL":
                        continue
                    if f == "operating_cash_flow" and re.search(r"purchase|investing|sale of", label):
                        continue          # label merged with the next row ('...operating activities purchase of ...'): numbers belong to another row
                    cur, pri, note = pick_values(nums, rev)
                    if cur is None:
                        continue
                    if f in ("eps_basic", "eps_diluted") and abs(cur) > 100000:
                        continue
                    add(f, kind, pg, basis, label, cur, pri, note, unit if f not in ("eps_basic", "eps_diluted") else "INR per share",
                        mult if f not in ("eps_basic", "eps_diluted") else 1.0,
                        review=("" if unit != "unknown" else "unit_not_detected"))
                    found.add(f)
                if kind == "PL" and "pat_attributable_to_owners" not in found and P["pat_attributable_to_owners"].search(label) \
                        and re.search(r"profit|income|loss", label):
                    cur, pri, note = pick_values(nums, rev)
                    if cur is not None:
                        add("pat_attributable_to_owners", kind, pg, basis, label, cur, pri, note, unit, mult,
                            review=("" if unit != "unknown" else "unit_not_detected"))
                        found.add("pat_attributable_to_owners")
                if kind == "BS" and DEBT_ROW.search(label) and (pg, label, tuple(nums)) not in debt_seen:
                    cur, pri, note = pick_values(nums, rev)
                    if cur is not None:
                        debt_seen.add((pg, label, tuple(nums)))
                        debt_parts.append((pg, basis, label, cur, unit, mult))
                ptext = texts[pg].lower()
                if nbfc_mode and kind == "BS" and "total_assets" not in found and label == "total" and "financial assets" in ptext                         and "liabilities and equity" not in ptext[:400]:
                    cur, pri, note = pick_values(nums, rev)       # NBFC / insurer: unlabelled 'Total' under the ASSETS list
                    if cur is not None:
                        add("total_assets", kind, pg, basis, label, cur, pri, note, unit, mult,
                            review="nbfc_layout: unlabelled 'Total' row at end of assets list used")
                        found.add("total_assets")
                if nbfc_mode and kind == "BS" and "total_equity_and_liabilities" not in found and label == "total" and "liabilities and equity" in ptext[:400]:
                    cur, pri, note = pick_values(nums, rev)       # NBFC / insurer: unlabelled 'Total' at end of liabilities+equity
                    if cur is not None:
                        add("total_equity_and_liabilities", kind, pg, basis, label, cur, pri, note, unit, mult,
                            review="nbfc_layout: unlabelled 'Total' row at end of liabilities and equity used")
                        found.add("total_equity_and_liabilities")
                if kind == "BS" and "total_assets" not in found and label == "total" and "capital and liabilities" in text.lower():
                    cur, pri, note = pick_values(nums, rev)       # banks / insurers: first 'Total' row
                    if cur is not None:
                        add("total_assets", kind, pg, basis, label, cur, pri, note, unit, mult,
                            review="bank_or_insurer_layout: 'Total' row used")
                        found.add("total_assets")
    if debt_parts:
        pg, basis, _, _, unit, mult = debt_parts[0]
        add("total_debt", "BS", pg, basis, " + ".join(f"{l} [{c:,.0f}]" for _, _, l, c, _, _ in debt_parts),
            sum(c for *_, c, _, _ in debt_parts), None, "", unit, mult, method="DERIVED",
            review="sum of borrowings rows on the balance-sheet face (lease liabilities excluded)")

    # --- ratios reported in the text (ROE, book value per share) --------------
    ratio_pats = {
        "roe_reported_pct": re.compile(r"^return on (average )?(net worth|equity|shareholders'? ?(funds|equity)|average equity|networth)"),
        "book_value_per_share": re.compile(r"^(net )?book value( per (equity )?share)?|^net worth per share"),
    }
    found_ratio = set()
    for i, t in enumerate(texts):
        low = t.lower()
        if not ("return on" in low or "book value" in low or "net worth per share" in low):
            continue
        for label, nums in page_rows(doc[i]):
            for f, pat in ratio_pats.items():
                if f in found_ratio or not nums or not pat.search(label):
                    continue
                cur = next((x for x in nums if x is not None), None)
                if cur is None or abs(cur) > 100000:
                    continue
                add(f, "RATIO", i, basis_for["BS"][1] if basis_for["BS"] else "unspecified", label, cur, None,
                    "", "% " if f.startswith("roe") else "INR per share", 1.0,
                    review="ratio taken from report text (key-ratios table); basis/definition not verified")
                found_ratio.add(f)
    out["meta"]["debt_rows"] = len(debt_parts)
    doc.close()
    return out


def job(args):
    sym, fy, pdf, end_year = args
    cache = CACHE / f"{sym.replace('&', '_')}__{fy}.json"
    if cache.exists():
        try:
            if json.loads(cache.read_text(encoding="utf-8")).get("extractor_version") == EXTRACTOR_VERSION:
                return sym, fy, "CACHED"
        except Exception:
            pass
    try:
        res = extract_pdf(BASE / pdf, sym, fy, end_year)
    except Exception as e:  # never let one PDF stop the batch
        res = {"fields": [], "meta": {}, "errors": [f"{type(e).__name__}: {e}"]}
    res.update(extractor_version=EXTRACTOR_VERSION, nse_symbol=sym, financial_year=fy, source_pdf=pdf)
    cache.write_text(json.dumps(res), encoding="utf-8")
    return sym, fy, f"{len(res['fields'])} fields" + (" ERR" if res["errors"] else "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="extract only this NSE symbol")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    m = build_manifest()
    ready = m[m.status == "READY"]
    if a.only:
        ready = ready[ready.nse_symbol == a.only]
    print(f"Manifest: {len(m)} company-years | clean & ready: {(m.status == 'READY').sum()} | to run now: {len(ready)}", flush=True)
    jobs = [(r.nse_symbol, r.financial_year, r.source_pdf, 2000 + int(r.financial_year[-2:])) for r in ready.itertuples()]
    done = 0
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(job, j) for j in jobs]
        for f in as_completed(futs):
            done += 1
            sym, fy, msg = f.result()
            print(f"[{done}/{len(jobs)}] {sym} {fy}: {msg}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
