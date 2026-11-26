# Phase 3B - Annual financial data QA report

Company-years: 250 (50 companies x 5 years). With a report: 246. Unavailable and documented: 4.
Annual data only (FY2021-22 to FY2025-26); no quarterly data, prices, labels or ML.

## Verification status of company-years
```
                            company_years
verification_status                      
AUTO_VERIFIED_NO_FLAGS                 96
FLAGGED_REVIEW                         59
MANUAL_CHECK_FOUND_ISSUES              36
MANUALLY_VERIFIED                      22
UNRESOLVED_POOR_EXTRACTION             20
FLAGGED_MANUALLY_CHECKED               13
UNAVAILABLE_DOCUMENTED                  4
```

Value check: every extracted value was searched on its cited PDF page: VERIFIED_ON_PAGE 3440; DERIVED_NOT_CHECKED 184; NO_VALUE 1.

## Financial-year-wise coverage (core = revenue/income, PAT, total assets, equity, operating cash flow)
```
                reports  complete_core  partial  poor  avg_core_fields  unavailable_company_years
financial_year                                                                                   
FY_2021_22           48             22       20     6         4.020833                        2.0
FY_2022_23           48             20       23     5         4.020833                        2.0
FY_2023_24           50             23       20     7         4.000000                        NaN
FY_2024_25           50             28       19     3         4.280000                        NaN
FY_2025_26           50             25       23     2         4.200000                        NaN
```

## Field-wise missing values (company-years with a report)
```
                               missing   of  missing_pct
revenue_from_operations             80  246         32.5
total_income                        59  246         24.0
other_income                        59  246         24.0
finance_costs                       40  246         16.3
depreciation_amortisation           49  246         19.9
profit_before_tax                   57  246         23.2
pat                                 48  246         19.5
pat_attributable_to_owners         201  246         81.7
eps_basic                           65  246         26.4
eps_diluted                         63  246         25.6
total_assets                        27  246         11.0
total_equity_and_liabilities        38  246         15.4
total_equity                       103  246         41.9
equity_attributable_to_owners      131  246         53.3
total_liabilities                   87  246         35.4
total_debt                          76  246         30.9
cash_and_equivalents                76  246         30.9
operating_cash_flow                 27  246         11.0
closing_cash_cf                     66  246         26.8
roe_reported_pct                    49  246         19.9
book_value_per_share               121  246         49.2
```

Reasons for blank values (every blank is listed in qa_blank_value_reasons.csv):
```
                               blank_cells
t                                         
NOT_FOUND_BY_EXTRACTOR                1353
NOT_APPLICABLE_OR_NOT_PRINTED           91
NO_REPORT_AVAILABLE                     84
REJECTED_BY_QA_RULE                     43
NOT_APPLICABLE                          35
```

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

## Remaining flags (qa_flag_review.csv)
```
                                      flags
flag                                       
prior_col_differs_from_previous_year     60
value_rejected                           36
mixed_statement_basis                    19
pat_gt_revenue                            2
```

Prior-year mismatch assessment:
```
                                                      flags
assessment                                                 
BASIS_SWITCH_consolidated_vs_standalone                  25
LIKELY_MISREAD_gt_35PCT_manual_check                     25
PROBABLE_RESTATEMENT_5_to_35PCT_check_note_in_report      6
NEGLIGIBLE_LE_5PCT_rounding_or_reclassification           4
```

## Company-wise summary (qa_company_summary.csv)
```
            years_with_report  avg_core_fields  flagged_years  values_verified  values_not_on_page                worst_status
nse_symbol                                                                                                                    
ADANIENT                    5              4.4              1             65.0                 0.0  UNRESOLVED_POOR_EXTRACTION
ADANIPORTS                  5              4.8              1             75.0                 0.0              FLAGGED_REVIEW
APOLLOHOSP                  5              4.2              1             72.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
ASIANPAINT                  5              4.2              2             61.0                 0.0              FLAGGED_REVIEW
AXISBANK                    5              3.0              2             60.0                 0.0  UNRESOLVED_POOR_EXTRACTION
BAJAJ-AUTO                  5              2.4              1             63.0                 0.0  UNRESOLVED_POOR_EXTRACTION
BAJAJFINSV                  5              4.0              0             80.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
BAJFINANCE                  5              4.2              0             83.0                 0.0      AUTO_VERIFIED_NO_FLAGS
BEL                         5              4.8              4             70.0                 0.0              FLAGGED_REVIEW
BHARTIARTL                  5              4.6              5             82.0                 0.0              FLAGGED_REVIEW
BSE                         5              3.8              1             74.0                 0.0              FLAGGED_REVIEW
CIPLA                       5              3.6              3             58.0                 0.0  UNRESOLVED_POOR_EXTRACTION
COALINDIA                   5              3.6              3             51.0                 0.0              FLAGGED_REVIEW
DRREDDY                     5              4.0              4             63.0                 0.0              FLAGGED_REVIEW
EICHERMOT                   5              4.6              0             77.0                 0.0      AUTO_VERIFIED_NO_FLAGS
ETERNAL                     5              4.0              2             64.0                 0.0  UNRESOLVED_POOR_EXTRACTION
GRASIM                      5              4.2              4             65.0                 0.0              FLAGGED_REVIEW
HCLTECH                     5              5.0              2             80.0                 0.0              FLAGGED_REVIEW
HDFCBANK                    5              5.0              0             58.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
HDFCLIFE                    5              4.0              1             46.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
HINDALCO                    5              2.6              1             70.0                 0.0  UNRESOLVED_POOR_EXTRACTION
HINDUNILVR                  5              3.6              2             68.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
ICICIBANK                   5              4.0              3             70.0                 0.0              FLAGGED_REVIEW
INDIGO                      5              3.8              0             58.0                 0.0      AUTO_VERIFIED_NO_FLAGS
INFY                        5              4.6              3             68.0                 0.0    FLAGGED_MANUALLY_CHECKED
ITC                         5              4.0              2             74.0                 0.0              FLAGGED_REVIEW
JIOFIN                      3              2.4              1             37.0                 0.0  UNRESOLVED_POOR_EXTRACTION
JSWSTEEL                    5              3.8              2             74.0                 0.0              FLAGGED_REVIEW
KOTAKBANK                   5              4.6              2             55.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
LT                          5              5.0              0             94.0                 0.0      AUTO_VERIFIED_NO_FLAGS
M&M                         5              4.4              5             73.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
MARUTI                      5              5.0              2             90.0                 0.0              FLAGGED_REVIEW
MAXHEALTH                   5              3.6              3             64.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
NESTLEIND                   3              3.0              1             48.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
NTPC                        5              5.0              0             86.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
ONGC                        5              4.2              4             81.0                 0.0              FLAGGED_REVIEW
POWERGRID                   5              3.6              1             71.0                 0.0  UNRESOLVED_POOR_EXTRACTION
RELIANCE                    5              4.2              3             71.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
SBILIFE                     5              2.0              2             28.0                 0.0  UNRESOLVED_POOR_EXTRACTION
SBIN                        5              4.2              2             44.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
SHRIRAMFIN                  5              3.6              2             72.0                 0.0  UNRESOLVED_POOR_EXTRACTION
SUNPHARMA                   5              4.8              0             91.0                 0.0      AUTO_VERIFIED_NO_FLAGS
TATACONSUM                  5              3.8              2             72.0                 0.0  UNRESOLVED_POOR_EXTRACTION
TATASTEEL                   5              5.0              0             92.0                 0.0      AUTO_VERIFIED_NO_FLAGS
TCS                         5              4.8              0             83.0                 0.0      AUTO_VERIFIED_NO_FLAGS
TECHM                       5              4.6              3             83.0                 0.0              FLAGGED_REVIEW
TITAN                       5              3.8              1             73.0                 0.0  UNRESOLVED_POOR_EXTRACTION
TMPV                        5              4.8              5             79.0                 0.0              FLAGGED_REVIEW
TRENT                       5              3.6              2             56.0                 0.0   MANUAL_CHECK_FOUND_ISSUES
ULTRACEMCO                  5              3.2              3             68.0                 0.0  UNRESOLVED_POOR_EXTRACTION
```

## Manually verified values - sources and page references
manual_verification.csv holds 396 values for 15 companies: PDF path, PDF page, printed row label, the numbers printed on that row, unit, basis, source URL and a cross-year check against the next report. Status counts: VERIFIED 293; CHECK_MISMATCH 45; ON_PAGE_NO_NEXT_REPORT_FIGURE 32; VERIFIED_MINOR_RESTATEMENT_LE_5PCT 17; NOT_ON_PAGE 9.

## Known limitations
- The cross-year check cannot tell which of two reports is right when they disagree; such cells stay flagged (not guessed).
- Derived values (operating profit, total debt, total liabilities, bank equity, ROE) are labelled DERIVED and are never reported as printed.
- Statements of one company-year can mix consolidated and standalone; see the mixed_statement_basis flag.
- EPS is not comparable across bonus issues / splits; see eps_comparability_note.