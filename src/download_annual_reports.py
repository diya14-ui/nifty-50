"""
NIFTY 50 annual-report downloader (Phase 3A).

PURPOSE
-------
For every company in data/processed/nifty50_companies_verified.csv this script:
  1. asks NSE India which annual reports it has published for the company,
  2. downloads the reports for FY 2021-22 ... FY 2025-26 as PDF files into
     data/raw/annual_reports/<FY folder>/<SYMBOL>.pdf,
  3. records one row per (company, financial year, report number) in
     data/raw/download_logs/annual_report_download_log.csv.

SAFETY RULES BUILT IN
---------------------
* An existing file is NEVER overwritten or deleted.
* A report that is already on disk (and is a valid PDF) is skipped - no
  network download is made for it.
* Every download goes to a temporary folder first, is checked to be a real
  PDF, and is only then moved into the raw-data folder.
* Missing information is left blank in the log. Nothing is invented.
* The log is updated in place (no duplicate rows) and saved after every
  company, so an interrupted run loses nothing.

RUN (from the project root, with the project's virtual environment):
    .venv\\Scripts\\python.exe src\\download_annual_reports.py
"""

import hashlib
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
import pandas as pd
from nse import (
    NSE,
    MemoryCookieStore,
    NSEFileUnavailableError,
    RetryConfig,
)


# ==========================================================
# 1. SETTINGS
# ==========================================================

# This script lives in ML/src/, so the project root is one level up.
BASE_DIR = Path(__file__).resolve().parent.parent

COMPANY_FILE = (
    BASE_DIR / "data" / "processed" / "nifty50_companies_verified.csv"
)
REPORT_DIR = BASE_DIR / "data" / "raw" / "annual_reports"
LOG_DIR = BASE_DIR / "data" / "raw" / "download_logs"
LOG_FILE = LOG_DIR / "annual_report_download_log.csv"
RUN_LOG_FILE = LOG_DIR / "annual_report_download_run.log"

# NSE metadata gives the financial year as (fromYr, toYr).
FINANCIAL_YEARS = {
    "FY_2021_22": ("2021", "2022"),
    "FY_2022_23": ("2022", "2023"),
    "FY_2023_24": ("2023", "2024"),
    "FY_2024_25": ("2024", "2025"),
    "FY_2025_26": ("2025", "2026"),
}

# True  = process only Reliance (safe test)
# False = process every company in the CSV
TEST_MODE = False
TEST_SYMBOL = "RELIANCE"

# --- Politeness towards NSE (the nse library also limits itself to
# 3 requests/second and retries timeouts and HTTP 429/5xx on its own) ---
NETWORK_TIMEOUT_SECONDS = 60
PAUSE_BETWEEN_COMPANIES_SECONDS = 2
PAUSE_AFTER_EACH_DOWNLOAD_SECONDS = 1

# If NSE blocks us (e.g. HTTP 403, expired cookies) we open a fresh session
# and try again. Attempts include the first try.
MAX_SESSION_ATTEMPTS = 3
SESSION_RESTART_PAUSE_SECONDS = 15      # multiplied by the attempt number

# Stop the whole run early (progress is saved) if this many companies in a
# row fail completely - NSE is probably blocking or unreachable.
MAX_CONSECUTIVE_FAILED_COMPANIES = 3

# Warn at start-up if the drive has less free space than this.
MIN_FREE_DISK_GB = 5

# Columns of the download log, in order.
LOG_COLUMNS = [
    "nse_symbol",
    "company_name",
    "nse_company_name",     # company name as NSE itself spells it (identity check)
    "financial_year",
    "report_number",        # 1 normally; 2, 3... if NSE lists several reports
    "document_type",
    "statement_type",       # NSE does not say consolidated/standalone
    "status",
    "publication_date",     # NSE broadcast date/time (blank if NSE has none)
    "dissemination_date",
    "submission_type",
    "source_url",
    "local_file",           # path relative to the project root
    "file_size_bytes",      # measured on disk
    "nse_reported_size",    # size text reported by NSE (usually blank)
    "expected_size_bytes",  # true size NSE embeds in some file names (else blank)
    "integrity_check",      # OK_* or SUSPECT_* - see check_integrity()
    "sha256",               # fingerprint of the PDF, for verification
    "download_timestamp",   # when the file was saved to disk
    "last_checked",         # when this script last verified the record
    "error",
    "notes",
]

# One log row per (company, financial year, report number).
KEY_COLUMNS = ["nse_symbol", "financial_year", "report_number"]

# Status values written to the log.
DOWNLOADED = "DOWNLOADED"                    # downloaded in this run
ALREADY_DOWNLOADED = "ALREADY_DOWNLOADED"    # valid file already on disk
NOT_FOUND = "NOT_FOUND"                      # NSE lists no report for the year
UNAVAILABLE_ON_NSE = "UNAVAILABLE_ON_NSE"    # NSE lists it, but file is 404
FAILED = "FAILED"                            # any other error

logger = logging.getLogger("annual_report_downloader")


# ==========================================================
# 2. SMALL HELPERS
# ==========================================================

def setup_logging():
    """Send messages to the screen and to a run-log file."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")

    # The nse library reports its own retries ("Retry 1/5 ...") through the
    # 'nse' logger; send those to the same places so they are visible.
    nse_logger = logging.getLogger("nse")
    nse_logger.setLevel(logging.INFO)
    nse_logger.handlers.clear()

    for handler in (
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(RUN_LOG_FILE, encoding="utf-8"),
    ):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        nse_logger.addHandler(handler)


def now_iso():
    """Current local time with timezone, e.g. 2026-11-26T12:30:05+05:30."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def clean_filename(value):
    """Keep only characters that are safe in a Windows file name."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value))


def report_file_name(symbol, report_number):
    """
    SYMBOL.pdf for the first report of a year, SYMBOL_2.pdf, SYMBOL_3.pdf...
    for any further reports NSE lists for the same year. Report 1 always keeps
    the plain name, so adding a later report never renames an existing file.
    """
    suffix = "" if int(report_number) == 1 else f"_{report_number}"
    return f"{clean_filename(symbol)}{suffix}.pdf"


def nse_file_id(report):
    """
    Sorting key for NSE reports of the same year. NSE file names look like
    'AR_27322_RELIANCE_2024_2025_...'; the number grows with every new
    submission, so earlier filings sort first and the order never changes
    when a later filing (e.g. a revision) is added. Older file names have no
    number and sort last, by name.
    """
    url = str(report.get("fileName", ""))
    match = re.search(r"/AR_(\d+)_", url)
    return (0, int(match.group(1)), url) if match else (1, 0, url)


def replace_with_retry(source, destination, attempts=5):
    """
    os.replace(), retried briefly. On Windows, OneDrive or antivirus can hold
    a freshly written file for a moment and make the rename fail.
    """
    for attempt in range(1, attempts + 1):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == attempts:
                raise
            time.sleep(attempt)


def clean_value(value):
    """
    NSE uses '-' (or null) when a value is unknown. Turn those into an empty
    string so the log shows a real blank, not a fake value.
    """
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text in ("-", "::", "nan", "None") else text


def make_absolute_url(url):
    """Convert an NSE-relative document URL to an absolute URL."""
    url = clean_value(url)

    if url.startswith("//"):
        return "https:" + url

    if url.startswith("/"):
        return urljoin("https://www.nseindia.com", url)

    return url


def relative_path(path):
    """Store paths relative to the project root so the log stays portable."""
    try:
        return Path(path).resolve().relative_to(BASE_DIR).as_posix()
    except ValueError:
        return str(path)


def sha256_of(path):
    """SHA-256 fingerprint of a file (read in chunks, safe for big PDFs)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_valid_pdf(path):
    """A usable PDF is non-empty and starts with the '%PDF-' signature."""
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
        with path.open("rb") as handle:
            return b"%PDF-" in handle.read(1024)
    except OSError:
        return False


def has_eof_marker(path):
    """
    True if '%%EOF' appears near the end of the PDF. A missing marker can
    mean a truncated file, so it is reported as a warning in the log.
    """
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(handle.tell() - 8192, 0))
            return b"%%EOF" in handle.read()
    except OSError:
        return False


OK_SIZE = "OK_SIZE_MATCHES_NSE_FILE_NAME"     # strongest evidence of completeness
OK_EOF = "OK_PDF_END_MARKER_PRESENT"          # no size to compare; end marker seen
SUSPECT_SIZE = "SUSPECT_SIZE_MISMATCH"        # smaller/larger than NSE says
SUSPECT_EOF = "SUSPECT_NO_PDF_END_MARKER"     # file ends without %%EOF


def expected_size_from_url(url):
    """
    Newer NSE file names contain the true size in bytes, for example
    'AR_29285_RELIANCE_2025_2026_A_11007429_...pdf' (11,007,429 bytes).
    Returns that number, or None when the name does not carry one. Only used
    for direct .pdf URLs; for .zip URLs the number could describe the archive.
    """
    if not url.lower().endswith(".pdf"):
        return None
    match = re.search(r"_A_(\d{5,})_", url)
    return int(match.group(1)) if match else None


def check_integrity(path, report_url):
    """
    Decide whether a saved PDF looks complete.
    Returns (integrity_check, expected_size_text, warning_note).

    NSE sometimes serves incomplete files (the server's own copy is cut short),
    and a cut-off PDF still starts with '%PDF-', so the header check alone
    cannot catch it. We therefore also compare with the size in NSE's file
    name (when present) and look for the '%%EOF' end marker.
    """
    actual = Path(path).stat().st_size
    expected = expected_size_from_url(report_url)

    if expected is not None and actual != expected:
        return SUSPECT_SIZE, str(expected), (
            f"WARNING: file is {actual:,} bytes but NSE's file name says "
            f"{expected:,}; the file is probably truncated at NSE's end."
        )
    if expected is not None:
        return OK_SIZE, str(expected), ""
    if not has_eof_marker(path):
        return SUSPECT_EOF, "", (
            "WARNING: PDF end-of-file marker not found; file may be truncated."
        )
    return OK_EOF, "", ""


# ==========================================================
# 3. COMPANY LIST
# ==========================================================

def load_companies():
    """Read, validate and (in test mode) filter the verified company list."""
    if not COMPANY_FILE.exists():
        raise FileNotFoundError(
            f"Company CSV not found:\n{COMPANY_FILE}\n"
            "Check that the file exists in data/processed/."
        )

    companies = pd.read_csv(COMPANY_FILE)

    if "nse_symbol" not in companies.columns:
        raise ValueError(
            "The company CSV must contain a column named 'nse_symbol'."
        )

    companies["nse_symbol"] = (
        companies["nse_symbol"].astype("string").str.strip().str.upper()
    )
    companies = companies.dropna(subset=["nse_symbol"])
    companies = companies[companies["nse_symbol"] != ""]
    companies = companies.drop_duplicates(subset=["nse_symbol"])

    # Symbols such as 'M&M' become 'M_M' in file names. Make sure two
    # different symbols can never end up sharing one file name. (Checked on
    # the full list, even in test mode.)
    cleaned = companies["nse_symbol"].map(clean_filename)
    clashes = companies.loc[cleaned.duplicated(keep=False), "nse_symbol"]
    if not clashes.empty:
        raise ValueError(
            "These symbols would share a file name: "
            f"{sorted(clashes.tolist())}. Adjust clean_filename()."
        )

    if TEST_MODE:
        companies = companies[companies["nse_symbol"] == TEST_SYMBOL]

    if companies.empty:
        raise ValueError(
            "No companies found. Check the CSV and the NSE symbol values."
        )

    return companies


# ==========================================================
# 4. DOWNLOAD LOG (one row per company + year + report number)
# ==========================================================

def load_log():
    """Load the existing log (if any) and guarantee the expected columns."""
    if not LOG_FILE.exists():
        return pd.DataFrame(columns=LOG_COLUMNS)

    log_df = pd.read_csv(
        LOG_FILE, dtype=str, keep_default_na=False, encoding="utf-8-sig"
    )
    log_df = log_df.reindex(columns=LOG_COLUMNS, fill_value="")

    # Logs written by older versions had no report_number column.
    log_df.loc[log_df["report_number"] == "", "report_number"] = "1"

    # Collapse any duplicates left by older versions.
    return log_df.drop_duplicates(subset=KEY_COLUMNS, keep="last")


def upsert_records(log_df, records):
    """Insert new rows and replace existing rows that have the same key."""
    if not records:
        return log_df

    new_df = pd.DataFrame(records).reindex(columns=LOG_COLUMNS, fill_value="")
    combined = pd.concat([log_df, new_df], ignore_index=True)
    combined = combined.drop_duplicates(subset=KEY_COLUMNS, keep="last")

    return combined.sort_values(KEY_COLUMNS, kind="stable").reset_index(
        drop=True
    )


def save_log(log_df):
    """
    Save the log safely: write a temporary file, then swap it in. If the CSV
    is open in Excel, Windows blocks the swap; we warn and try again later.
    """
    temp_file = LOG_FILE.with_name(LOG_FILE.name + ".tmp")
    log_df.to_csv(temp_file, index=False, encoding="utf-8-sig")

    try:
        os.replace(temp_file, LOG_FILE)
    except PermissionError:
        logger.error(
            "Could not update %s (is it open in Excel?). "
            "Close it; the next save will retry. Pending data is in %s",
            LOG_FILE.name,
            temp_file.name,
        )


def previous_download_time(log_df, key):
    """Look up the download time stored earlier for the same record."""
    symbol, financial_year, report_number = key
    match = log_df[
        (log_df["nse_symbol"] == symbol)
        & (log_df["financial_year"] == financial_year)
        & (log_df["report_number"] == report_number)
    ]
    for value in match["download_timestamp"]:
        if value:
            return value
    return ""


def make_record(symbol, company_name, financial_year, report_number, **fields):
    """Create one complete log row; unspecified fields stay blank."""
    record = {column: "" for column in LOG_COLUMNS}
    record.update(
        nse_symbol=symbol,
        company_name=company_name,
        financial_year=financial_year,
        report_number=str(report_number),
        document_type="Annual Report",
        statement_type="NOT_SPECIFIED_BY_NSE",
        last_checked=now_iso(),
    )
    record.update(fields)
    return record


# ==========================================================
# 4B. NSE CONNECTION (can be restarted if NSE blocks us)
# ==========================================================

class NSEConnection:
    """
    Holds the NSE client. Cookies are kept in memory only, so every run (and
    every restart) starts with fresh cookies instead of re-using an old,
    possibly expired cookies.txt from a previous run.
    """

    def __init__(self):
        self.client = None
        self.open()

    def open(self):
        self.client = NSE(
            download_folder=str(LOG_DIR),
            timeout=NETWORK_TIMEOUT_SECONDS,
            cookie_store=MemoryCookieStore(),
            retry_config=RetryConfig(total=5, max_backoff_wait=30),
        )

    def close(self):
        if self.client is not None:
            try:
                self.client.exit()
            except Exception as error:
                logger.warning("Could not close NSE session cleanly: %s", error)
            self.client = None

    def restart(self, pause_seconds):
        """Close the session, wait, and open a new one with fresh cookies."""
        logger.warning(
            "Restarting NSE session after a %d-second pause...", pause_seconds
        )
        self.close()
        time.sleep(pause_seconds)
        try:
            self.open()
        except httpx.HTTPError as error:
            # Leave client empty; the caller's next attempt will try again.
            logger.error("Could not reopen NSE session: %s", error)
            self.client = None


def call_with_session_restart(conn, operation, description):
    """
    Run operation(nse_client). The nse library already retries timeouts and
    HTTP 429/5xx by itself. If a network/HTTP error still comes through
    (for example HTTP 403 when NSE rejects stale cookies), restart the session
    and try again, up to MAX_SESSION_ATTEMPTS times.

    Not retried (raised straight away): NSEFileUnavailableError (HTTP 404, a
    real "file is not there") and non-network errors such as "not a PDF".
    """
    for attempt in range(1, MAX_SESSION_ATTEMPTS + 1):
        try:
            if conn.client is None:
                conn.open()
            return operation(conn.client)
        except httpx.HTTPError as error:
            if attempt == MAX_SESSION_ATTEMPTS:
                raise
            logger.warning(
                "%s failed (attempt %d/%d): %s: %s",
                description, attempt, MAX_SESSION_ATTEMPTS,
                type(error).__name__, error,
            )
            conn.restart(SESSION_RESTART_PAUSE_SECONDS * attempt)


# ==========================================================
# 5. DOWNLOADING ONE REPORT
# ==========================================================

def download_report(nse, report_url, destination):
    """
    Download one NSE report (PDF, or ZIP containing a PDF) and save it as
    `destination`.

    Steps:
      1. Download into a fresh temporary folder. (The NSE library returns any
         file that already exists in its target folder without checking it,
         so we never point it at the real data folders.)
      2. If NSE served a ZIP, the library extracts the first file inside it.
      3. Confirm the result is a real, non-empty PDF.
      4. Copy it next to the destination as '<name>.part' and rename it into
         place, so a half-written file can never appear as a finished report.

    NSE sometimes serves a plain PDF under a '.zip' file name. The library
    then fails with BadZipFile but leaves the raw file untouched in the
    staging folder, so in that case we use that raw file - and it still has to
    pass the PDF check below.

    Returns (destination, name_of_downloaded_file, was_real_zip).
    Raises FileExistsError if `destination` already exists (never overwrites).
    Raises NSEFileUnavailableError if NSE answers HTTP 404.
    Raises ValueError if the downloaded content is not a PDF.
    """
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite {destination}")

    destination.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix="nse_download_", ignore_cleanup_errors=True
    ) as staging_name:
        was_real_zip = report_url.lower().endswith(".zip")

        try:
            downloaded = Path(
                nse.download_document(report_url, folder=staging_name)
            )
        except zipfile.BadZipFile:
            raw_file = Path(staging_name) / Path(urlparse(report_url).path).name
            if not raw_file.is_file():
                raise
            downloaded = raw_file
            was_real_zip = False

        if not is_valid_pdf(downloaded):
            raise ValueError(
                f"Downloaded file '{downloaded.name}' is not a valid PDF "
                f"(size: {downloaded.stat().st_size if downloaded.exists() else 0} bytes)."
            )

        part_file = destination.with_name(destination.name + ".part")
        try:
            shutil.copyfile(downloaded, part_file)
            replace_with_retry(part_file, destination)
        finally:
            if part_file.exists():
                part_file.unlink()

        return destination, downloaded.name, was_real_zip


# ==========================================================
# 6. PROCESSING ONE COMPANY
# ==========================================================

def fetch_report_list(conn, symbol):
    """Ask NSE for the company's annual-report metadata."""
    response = call_with_session_restart(
        conn,
        lambda nse: nse.annual_reports(symbol=symbol, segment="equities"),
        f"Report list for {symbol}",
    )

    if not isinstance(response, dict) or not isinstance(
        response.get("data"), list
    ):
        raise ValueError(
            "Unexpected response from NSE annual_reports(): expected a "
            "dictionary with a 'data' list."
        )

    return response["data"]


def process_one_report(conn, symbol, company_name, nse_company_name,
                       financial_year, report_number, report, total_reports,
                       log_df):
    """Handle one report: skip, download or record the problem."""
    report_url = make_absolute_url(report.get("fileName"))

    base = dict(
        nse_company_name=nse_company_name,
        publication_date=clean_value(report.get("broadcast_dttm")),
        dissemination_date=clean_value(report.get("disseminationDateTime")),
        submission_type=clean_value(report.get("submission_type")),
        source_url=report_url,
        nse_reported_size=clean_value(report.get("attFileSize")),
    )

    multi_note = (
        f"NSE lists {total_reports} reports for this year; this is "
        f"#{report_number} (ordered by NSE file ID)."
        if total_reports > 1 else ""
    )

    def record(**extra):
        if multi_note:
            extra["notes"] = f"{extra.get('notes', '')} {multi_note}".strip()
        return make_record(
            symbol, company_name, financial_year, report_number,
            **{**base, **extra},
        )

    # SYMBOL.pdf for report 1, SYMBOL_2.pdf ... for further reports.
    destination = (
        REPORT_DIR / financial_year / report_file_name(symbol, report_number)
    )
    key = (symbol, financial_year, str(report_number))

    try:
        parsed = urlparse(report_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("Invalid or missing HTTPS report URL in NSE data.")

        # --- Skip: a valid copy is already on disk -------------------
        if destination.exists():
            if not is_valid_pdf(destination):
                return record(
                    status=FAILED,
                    local_file=relative_path(destination),
                    file_size_bytes=str(destination.stat().st_size),
                    error=(
                        "An existing file is present but is not a valid PDF. "
                        "It was NOT overwritten. Move or rename it manually "
                        "and run again to re-download."
                    ),
                )

            stat = destination.stat()
            modified_time = datetime.fromtimestamp(
                stat.st_mtime
            ).astimezone().isoformat(timespec="seconds")
            logged_time = previous_download_time(log_df, key) or modified_time
            notes = ["Existing file reused; no new download made."]
            if logged_time == modified_time:
                # Files saved before the log had a timestamp column.
                notes.append(
                    "download_timestamp is the file's last-modified time "
                    "(no earlier download record)."
                )
            integrity, expected_size, warning = check_integrity(
                destination, report_url
            )
            if warning:
                notes.append(warning)
                logger.warning("%s %s: %s", symbol, financial_year, integrity)

            logger.info("SKIPPED (already downloaded): %s", destination.name)
            return record(
                status=ALREADY_DOWNLOADED,
                local_file=relative_path(destination),
                file_size_bytes=str(stat.st_size),
                expected_size_bytes=expected_size,
                integrity_check=integrity,
                sha256=sha256_of(destination),
                download_timestamp=logged_time,
                notes=" ".join(notes),
            )

        # --- Download ------------------------------------------------
        logger.info(
            "Downloading %s %s (report %s)...",
            symbol, financial_year, report_number,
        )
        saved_path, member_name, was_real_zip = call_with_session_restart(
            conn,
            lambda nse: download_report(nse, report_url, destination),
            f"Download {symbol} {financial_year}",
        )
        time.sleep(PAUSE_AFTER_EACH_DOWNLOAD_SECONDS)

        notes = []
        if was_real_zip:
            notes.append(f"Extracted from ZIP; PDF member: {member_name}.")
        elif report_url.lower().endswith(".zip"):
            notes.append(
                "NSE served a plain PDF under a .zip file name; "
                "no extraction was needed."
            )
        integrity, expected_size, warning = check_integrity(
            saved_path, report_url
        )
        if warning:
            notes.append(warning)
            logger.warning("%s %s: %s", symbol, financial_year, integrity)

        logger.info("SUCCESS: %s", saved_path.name)
        return record(
            status=DOWNLOADED,
            local_file=relative_path(saved_path),
            file_size_bytes=str(saved_path.stat().st_size),
            expected_size_bytes=expected_size,
            integrity_check=integrity,
            sha256=sha256_of(saved_path),
            download_timestamp=now_iso(),
            notes=" ".join(notes),
        )

    except NSEFileUnavailableError:
        logger.warning(
            "UNAVAILABLE ON NSE (HTTP 404): %s %s", symbol, financial_year
        )
        return record(
            status=UNAVAILABLE_ON_NSE,
            error=(
                "NSE lists this report but its file returns HTTP 404. "
                "Another source (company website / BSE) is needed."
            ),
        )

    except Exception as error:  # keep the run alive, log the reason
        logger.error(
            "FAILED: %s %s -> %s: %s",
            symbol, financial_year, type(error).__name__, error,
        )
        return record(status=FAILED, error=f"{type(error).__name__}: {error}")


def process_company(conn, company, log_df):
    """Return the log rows (one per financial year/report) for one company."""
    symbol = company["nse_symbol"]
    company_name = clean_value(company.get("company_name", ""))

    logger.info("-" * 60)
    logger.info("Processing: %s", symbol)

    try:
        reports = fetch_report_list(conn, symbol)
    except Exception as error:
        # Could not even get the list: record this for every financial year.
        logger.error(
            "COMPANY FAILED: %s -> %s: %s", symbol, type(error).__name__, error
        )
        return [
            make_record(
                symbol, company_name, financial_year, 1,
                status=FAILED,
                error=f"Could not fetch NSE report list: "
                      f"{type(error).__name__}: {error}",
            )
            for financial_year in FINANCIAL_YEARS
        ]

    logger.info("Reports listed by NSE (all years): %d", len(reports))

    # The company name as NSE spells it - lets us spot a wrong symbol mapping.
    nse_names = {
        clean_value(report.get("companyName"))
        for report in reports if clean_value(report.get("companyName"))
    }
    nse_company_name = " | ".join(sorted(nse_names))

    # Explain *why* a year is missing, without guessing a cause as fact.
    listed_years = sorted(
        clean_value(report.get("fromYr")) for report in reports
        if clean_value(report.get("fromYr"))
    )
    if not reports:
        missing_note = (
            "NSE returned NO annual reports at all for this symbol. Check the "
            "symbol mapping (renamed or newly listed company?)."
        )
    else:
        missing_note = (
            f"NSE has reports for other years (earliest starts {listed_years[0]}). "
            "The company may not have been listed or reporting then. "
            "Recorded as missing; nothing was filled in."
        )

    records = []

    for financial_year, (from_year, to_year) in FINANCIAL_YEARS.items():
        matching = [
            report for report in reports
            if (
                str(report.get("fromYr", "")).strip(),
                str(report.get("toYr", "")).strip(),
            ) == (from_year, to_year)
        ]

        # Remove exact duplicates (same file listed twice), then order by NSE
        # file ID so report numbers (1, 2, ...) never change between runs.
        unique = {}
        for report in matching:
            unique.setdefault(str(report.get("fileName", "")), report)
        matching = sorted(unique.values(), key=nse_file_id)

        if not matching:
            logger.warning("NOT FOUND: %s - %s", symbol, financial_year)
            records.append(make_record(
                symbol, company_name, financial_year, 1,
                nse_company_name=nse_company_name,
                status=NOT_FOUND,
                error="NSE lists no annual report for this financial year.",
                notes=missing_note,
            ))
            continue

        for number, report in enumerate(matching, start=1):
            records.append(process_one_report(
                conn, symbol, company_name, nse_company_name, financial_year,
                number, report, len(matching), log_df,
            ))

    return records


# ==========================================================
# 7. MAIN
# ==========================================================

def print_summary(run_records, log_df):
    """Show what happened in this run and sanity-check the log."""
    run_df = pd.DataFrame(run_records)

    logger.info("=" * 60)
    logger.info("RUN SUMMARY")
    logger.info("=" * 60)
    for status in (
        DOWNLOADED, ALREADY_DOWNLOADED, NOT_FOUND, UNAVAILABLE_ON_NSE, FAILED
    ):
        count = int((run_df["status"] == status).sum()) if len(run_df) else 0
        logger.info("%-20s %d", status + ":", count)

    if len(run_df):
        suspect = int(run_df["integrity_check"].str.startswith("SUSPECT").sum())
        logger.info("%-20s %d  (see 'integrity_check' column)", "SUSPECT files:", suspect)

    duplicates = int(log_df.duplicated(subset=KEY_COLUMNS).sum())
    logger.info("Log rows in total: %d | duplicate keys: %d", len(log_df), duplicates)
    logger.info("Download log: %s", LOG_FILE)
    logger.info("Run log:      %s", RUN_LOG_FILE)


def main():
    setup_logging()
    logger.info("=" * 60)
    logger.info("NIFTY 50 ANNUAL REPORT DOWNLOADER")
    logger.info("=" * 60)
    logger.info("TEST_MODE = %s", TEST_MODE)

    for financial_year in FINANCIAL_YEARS:
        (REPORT_DIR / financial_year).mkdir(parents=True, exist_ok=True)

    companies = load_companies()
    logger.info("Companies to process: %d", len(companies))
    logger.info("Financial years: %d", len(FINANCIAL_YEARS))

    free_gb = shutil.disk_usage(REPORT_DIR).free / 1024 ** 3
    logger.info("Free disk space: %.1f GB", free_gb)
    if free_gb < MIN_FREE_DISK_GB:
        logger.warning(
            "Less than %d GB free. A full run can need several GB of PDFs.",
            MIN_FREE_DISK_GB,
        )

    log_df = load_log()
    run_records = []
    exit_code = 0
    conn = None

    try:
        conn = NSEConnection()
        failed_in_a_row = 0

        for _, company in companies.iterrows():
            records = process_company(conn, company, log_df)
            run_records.extend(records)

            # Save after every company so progress is never lost.
            log_df = upsert_records(log_df, records)
            save_log(log_df)

            # Circuit breaker: every report of this company failed.
            if all(record["status"] == FAILED for record in records):
                failed_in_a_row += 1
            else:
                failed_in_a_row = 0

            if failed_in_a_row >= MAX_CONSECUTIVE_FAILED_COMPANIES:
                logger.error(
                    "%d companies in a row failed completely. NSE is probably "
                    "blocking or unreachable. Stopping early; progress is "
                    "saved. Wait a while, then run the script again - "
                    "finished files are skipped.",
                    failed_in_a_row,
                )
                exit_code = 2
                break

            time.sleep(PAUSE_BETWEEN_COMPANIES_SECONDS)

    except KeyboardInterrupt:
        logger.warning(
            "Stopped by the user. Companies already finished are saved in the "
            "log; run the script again to continue."
        )
        exit_code = 130

    except Exception as error:
        logger.error(
            "Could not start or finish the NSE session: %s: %s",
            type(error).__name__, error,
        )
        exit_code = 1

    finally:
        if conn is not None:
            conn.close()

    print_summary(run_records, log_df)
    logger.info("PROCESS %s", "COMPLETED" if exit_code == 0 else "ENDED EARLY")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
