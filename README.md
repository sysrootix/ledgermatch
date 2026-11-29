# LedgerMatch

**v0.1.0 — local, conservative reconciliation of two CSV exports.** Match orders against payouts, or another pair of ledgers, without a connection to a bank or payment provider. Standard-library Python 3.10+; no runtime dependencies, telemetry, or network calls. Read-only inputs; reports go to stdout. Not accounting software or payment execution.

## Quickstart

From a checkout, run one command (no install required):

```sh
python -m ledgermatch demo
```

The synthetic shop has a normal sale, a refund, a short payment, a repeated ID, a clear amount/date pair, an ambiguous amount/date group, and missing/extra entries. Expected exit **1** (exceptions are intentional); the JSON `summary` contains:

| Metric | Count |
| --- | ---: |
| Left / right rows | 9 / 7 |
| Pairs | 4 |
| Pairs with issues | 1 |
| Ambiguous left / right rows | 4 / 2 |
| Duplicate groups left / right | 1 / 0 |
| Unmatched left / right | 1 / 1 |

Check the refund pair has `amount_minor: -500`; `SHORT-01` has `amount_delta_minor: -50` (right minus left). The row with amount 3.20 matches via `amount_date`. No choice is made among the two `DUP-01` orders or the two 9.00 orders.

To run the example with explicit column mapping (or substitute your own paths):

```sh
python -m ledgermatch run ledgermatch/fixtures/orders.csv ledgermatch/fixtures/payouts.csv \
  --left-id order_ref --right-id order_ref \
  --left-amount gross --right-amount paid \
  --left-date order_day --right-date paid_day \
  --scale 2 --window-days 1 > report.json
```

Optional installation: `python -m pip install .` enables the identical `ledgermatch` command. The project is not published to a package registry.

## Inputs and matching contract

- Both files must be comma-separated, UTF-8 (optional BOM), with a unique, nonempty header and consistent field counts. Standard CSV quoting is supported. Map distinct amount/date columns on both sides; map both shared-ID columns or neither. Header names are case-sensitive and exact. Other columns are ignored.
- Amounts are signed major-unit decimal strings, e.g. `12.50` or `-5.00`; no grouping, currency symbols, exponents or excessive fractional digits. `--scale` (0–9, default 2) specifies decimal places. Amounts are parsed into signed integers in minor units, never binary floats or rounded. Use one currency and one scale across both files; convert subunit exports before use (or use scale 0 for same-unit integer exports). Dates must be ISO calendar `YYYY-MM-DD`. Field values are trimmed; IDs are otherwise exact and case-sensitive. Empty IDs mean missing.
- **Pass 1:** Pair a shared, nonempty ID only if it occurs exactly once on each side. Compare amounts and dates even if they disagree: report `amount_mismatch` and/or `date_outside_window`. Repeated IDs on either side are blocked from matching, including their counterpart(s); show all same-ID candidates rather than choosing.
- **Pass 2:** Among remaining eligible rows, build the candidate graph: exact signed amount, absolute date difference ≤ `--window-days` (0–36500, default 0), and no conflicting nonempty IDs. Pair only if each row has exactly one candidate and they point to each other. No greedy tie-breaker, fuzzy search, or iterative elimination. Existing ID pairs and blocked IDs are excluded from this pass.
- Repeated nonempty IDs or repeated normalized amount/date pairs within missing-ID rows are duplicate groups. Duplicates are diagnostics, not additional rows; they may overlap with unmatched or ambiguous rows. Rows with remaining candidates are ambiguous, and those with none unmatched. A row is never used twice. A unique ID is identity evidence, not evidence that the money reconciles.

### JSON report and exits

Output has `schema_version: 1`, `scale`, `window_days`, `clean`, `summary`, `pairs`, `ambiguous`, `duplicates`, and `unmatched`. Row references (`row` and `candidate_rows`) are one-based CSV *data record* numbers, not physical lines. Candidate lists refer to the opposite side. Rows include normalized ID (or `null`), date, and signed `amount_minor`; extra columns and paths are not echoed. `amount_delta_minor` and `date_delta_days` are signed right-minus-left. Pairs are ordered by left record number; other row lists follow input order. Duplicate groups follow first occurrence. Identical input and options produce byte-identical JSON, with no timestamps.

| Exit | Meaning |
| --- | --- |
| 0 | All rows paired and no issues or duplicate groups (header-only files are clean). |
| 1 | Valid report with at least one mismatch, ambiguous/unmatched row, or duplicate group. |
| 2 | Invalid options, malformed data, or unreadable input; error on stderr, no report. |

JSON may contain sensitive mapped values if you run it on real ledgers; keep it local and control access to input/output. For amounts beyond JavaScript's safe integer range, use a JSON reader supporting arbitrary-precision integers.

## Scope and alternatives

This MVP is for small/medium one-to-one reconciliations in memory. Candidate buckets can be quadratic when many amounts repeat (and ambiguity lists grow accordingly). No currency conversion, fees, net/gross adjustments, partial or batch payouts, timezone handling, automatic accounting decisions, or payment API calls. It does not establish uniqueness of a transaction from an amount/date match; review before acting.

Related open-source projects include [DataComPy](https://github.com/capitalone/datacompy), a general tabular comparison library with key joins and tolerances, and [reconcile](https://github.com/opensyndicate/reconcile), a settlement-focused matcher with optional LLM enrichment and greedy amount/date matching. LedgerMatch deliberately has a narrower local CSV-only scope, exact signed amounts, configurable column names, and a mutual-uniqueness rule rather than tie-breaking. This is a design comparison, not a claim of market uniqueness.

## Development

```sh
python -m unittest discover -s tests -v
```

Tests invoke the public CLI in subprocesses, including malformed inputs, precision, negative amounts, boundary dates, ID priority, duplicate groups and non-mutual candidates. CI tests three Python versions and smoke-tests the installed command. MIT licensed; see [LICENSE](LICENSE).
