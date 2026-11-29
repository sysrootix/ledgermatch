"""Read-only reconciliation with a deterministic, integer-money JSON report."""

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from importlib.resources import files
import json
import re
import sys

from . import __version__


@dataclass(frozen=True)
class Row:
    number: int
    id: str
    amount: int
    day: date

    def report(self):
        return {"row": self.number, "id": self.id or None,
                "amount_minor": self.amount, "date": self.day.isoformat()}


def money(value, scale):
    """Parse signed major-unit decimals exactly, without rounding or floats."""
    m = re.fullmatch(r"([+-]?)([0-9]+)(?:\.([0-9]+))?", value)
    if not m:
        raise ValueError("expected a signed decimal amount (no separators or exponent)")
    sign, whole, frac = m.groups()
    frac = frac or ""
    if len(frac) > scale:
        raise ValueError(f"amount has more than {scale} fractional digits")
    units = int(whole) * 10 ** scale + int(frac.ljust(scale, "0") or "0")
    return -units if sign == "-" else units


def load(stream, mapping, scale, label):
    reader = csv.reader(stream, strict=True)
    try:
        header = next(reader, None)
        if not header or any(not h for h in header) or len(set(header)) != len(header):
            raise ValueError(f"{label}: missing, empty or repeated header")
        cols = [v for v in mapping.values() if v is not None]
        if len(set(cols)) != len(cols):
            raise ValueError(f"{label}: mapped columns must be distinct")
        for col in cols:
            if col not in header:
                raise ValueError(f"{label}: missing mapped column {col!r}")
        ix = {k: header.index(v) for k, v in mapping.items() if v is not None}
        rows = []
        for n, fields in enumerate(reader, 1):
            try:
                if len(fields) != len(header):
                    raise ValueError("wrong field count")
                raw_date = fields[ix["date"]].strip()
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw_date):
                    raise ValueError("expected YYYY-MM-DD date")
                day = date.fromisoformat(raw_date)
                amount = money(fields[ix["amount"]].strip(), scale)
                ident = fields[ix["id"]].strip() if "id" in ix else ""
                rows.append(Row(n, ident, amount, day))
            except ValueError as exc:
                raise ValueError(f"{label}: data row {n}: {exc}") from exc
        return rows
    except csv.Error as exc:
        raise ValueError(f"{label}: invalid CSV near physical line {reader.line_num}: {exc}") from exc


def group_ids(rows):
    result = defaultdict(list)
    for row in rows:
        if row.id:
            result[row.id].append(row)
    return result


def duplicates(rows):
    grouped = defaultdict(list)
    for r in rows:
        key = ("id", r.id) if r.id else ("amount_date", r.amount, r.day)
        grouped[key].append(r)
    return [{"basis": key[0], "rows": [r.report() for r in group]}
            for key, group in grouped.items() if len(group) > 1]


def reconcile(left, right, scale, window):
    li, ri = group_ids(left), group_ids(right)
    blocked = {key for group in (li, ri) for key, v in group.items() if len(v) > 1}
    lm, rm = set(), set()
    pairs = []
    lc, rc = defaultdict(list), defaultdict(list)

    def pair(l, r, method):
        delta = r.amount - l.amount
        days = (r.day - l.day).days
        issues = []
        if delta:
            issues.append("amount_mismatch")
        if abs(days) > window:
            issues.append("date_outside_window")
        pairs.append({"method": method, "left": l.report(), "right": r.report(),
                      "amount_delta_minor": delta, "date_delta_days": days, "issues": issues})
        lm.add(l.number)
        rm.add(r.number)

    def edge(l, r):
        lc[l.number].append(r.number)
        rc[r.number].append(l.number)

    # Shared IDs have priority, but never choose within a duplicated ID.
    for key, group in li.items():
        if key not in ri:
            continue
        if key in blocked:
            for l in group:
                for r in ri[key]:
                    edge(l, r)
        else:
            pair(group[0], ri[key][0], "id")

    # Candidate graph for residual rows, excluding all rows with blocked IDs.
    # Group by exact integer amount to avoid a full cross-product of unequal amounts.
    by_amount = defaultdict(list)
    for r in right:
        if r.number not in rm and r.id not in blocked:
            by_amount[r.amount].append(r)
    for l in left:
        if l.number in lm or l.id in blocked:
            continue
        for r in by_amount[l.amount]:
            if l.id and r.id and l.id != r.id:
                continue
            if abs((r.day - l.day).days) <= window:
                edge(l, r)

    right_by_number = {r.number: r for r in right}
    for l in left:
        candidates = lc.get(l.number, [])
        if l.number in lm or l.id in blocked or len(candidates) != 1:
            continue
        r = right_by_number[candidates[0]]
        if len(rc[r.number]) == 1:
            pair(l, r, "amount_date")

    def residual(rows, matched, candidates):
        ambiguous, unmatched = [], []
        for r in rows:
            if r.number in matched:
                continue
            if candidates.get(r.number):
                ambiguous.append({"row": r.report(), "candidate_rows": sorted(candidates[r.number])})
            else:
                unmatched.append(r.report())
        return ambiguous, unmatched

    la, lu = residual(left, lm, lc)
    ra, ru = residual(right, rm, rc)
    ld, rd = duplicates(left), duplicates(right)
    pairs.sort(key=lambda p: p["left"]["row"])
    summary = {"left_rows": len(left), "right_rows": len(right), "pairs": len(pairs),
               "pairs_with_issues": sum(bool(p["issues"]) for p in pairs),
               "ambiguous_left": len(la), "ambiguous_right": len(ra),
               "unmatched_left": len(lu), "unmatched_right": len(ru),
               "duplicate_groups_left": len(ld), "duplicate_groups_right": len(rd)}
    clean = not any((summary["pairs_with_issues"], la, ra, lu, ru, ld, rd))
    return {"schema_version": 1, "scale": scale, "window_days": window, "clean": clean,
            "summary": summary, "pairs": pairs, "ambiguous": {"left": la, "right": ra},
            "duplicates": {"left": ld, "right": rd}, "unmatched": {"left": lu, "right": ru}}


def scale_value(value):
    number = int(value)
    if not 0 <= number <= 9:
        raise argparse.ArgumentTypeError("scale must be from 0 to 9")
    return number


def window_value(value):
    number = int(value)
    if not 0 <= number <= 36500:
        raise argparse.ArgumentTypeError("window must be from 0 to 36500 days")
    return number


def parser():
    p = argparse.ArgumentParser(prog="ledgermatch", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="compare two UTF-8 CSV files")
    run.add_argument("left")
    run.add_argument("right")
    for side in ("left", "right"):
        run.add_argument(f"--{side}-amount", required=True, help="amount column header")
        run.add_argument(f"--{side}-date", required=True, help="date column header")
        run.add_argument(f"--{side}-id", help="optional shared ID column header")
    run.add_argument("--scale", type=scale_value, default=2, help="fractional digits (default 2)")
    run.add_argument("--window-days", type=window_value, default=0, help="absolute day tolerance (default 0)")
    sub.add_parser("demo", help="compare synthetic retail fixtures (exit 1 by design)")
    return p


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    try:
        if args.command == "demo":
            root = files("ledgermatch").joinpath("fixtures")
            with root.joinpath("orders.csv").open("r", encoding="utf-8", newline="") as stream:
                left = load(stream, {"id": "order_ref", "amount": "gross", "date": "order_day"}, 2, "left")
            with root.joinpath("payouts.csv").open("r", encoding="utf-8", newline="") as stream:
                right = load(stream, {"id": "order_ref", "amount": "paid", "date": "paid_day"}, 2, "right")
            result = reconcile(left, right, 2, 1)
        else:
            if bool(args.left_id) != bool(args.right_id):
                raise ValueError("supply both ID columns or neither")
            datasets = []
            for side in ("left", "right"):
                mapping = {key: getattr(args, f"{side}_{key}") for key in ("id", "amount", "date")}
                with open(getattr(args, side), encoding="utf-8-sig", newline="") as stream:
                    datasets.append(load(stream, mapping, args.scale, side))
            result = reconcile(*datasets, args.scale, args.window_days)
        print(json.dumps(result, ensure_ascii=True, indent=2, sort_keys=True))
        return 0 if result["clean"] else 1
    except (ValueError, OSError) as exc:
        print(f"ledgermatch: {exc}", file=sys.stderr)
        return 2
