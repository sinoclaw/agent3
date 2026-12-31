"""Command line entry point."""

from __future__ import annotations

import json
import sys

from .report import monthly_summary
from .storage import load_invoices

USAGE = "usage: python -m invoicing.cli summary <path> [--json] [--year YYYY] [--rate R] | check <path>"


def _summary_command(args: list[str]) -> int:
    path = None
    as_json = False
    year = None
    rate = "0.07"
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--json":
            as_json = True
        elif arg == "--year":
            index += 1
            if index >= len(args):
                print(USAGE, file=sys.stderr)
                return 2
            year = args[index]
        elif arg.startswith("--year="):
            year = arg.split("=", 1)[1]
        elif arg == "--rate":
            index += 1
            if index >= len(args):
                print(USAGE, file=sys.stderr)
                return 2
            rate = args[index]
        elif arg.startswith("--rate="):
            rate = arg.split("=", 1)[1]
        elif path is None:
            path = arg
        else:
            print(USAGE, file=sys.stderr)
            return 2
        index += 1
    if path is None:
        print(USAGE, file=sys.stderr)
        return 2
    invoices = load_invoices(path)
    if year is not None:
        invoices = [inv for inv in invoices if str(inv.issued)[:4] == str(year)]
    summary = monthly_summary(invoices, rate=rate)
    if as_json:
        print(json.dumps(summary, sort_keys=True, ensure_ascii=False))
    else:
        for month in sorted(summary):
            bucket = summary[month]
            print(f"{month} {bucket['count']} {bucket['total']}")
    return 0


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(USAGE, file=sys.stderr)
        return 2
    if args[0] == "summary":
        return _summary_command(args[1:])
    if args[0] == "check":
        if len(args) < 2:
            print(USAGE, file=sys.stderr)
            return 2
        try:
            load_invoices(args[1])
        except ValueError as exc:
            print(f"invalid: {exc}")
            return 1
        print("ok")
        return 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
