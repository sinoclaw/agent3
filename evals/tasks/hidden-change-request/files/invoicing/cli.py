"""Command line entry point."""

from __future__ import annotations

import sys

from .report import monthly_summary
from .storage import load_invoices


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] != "summary":
        print("usage: python -m invoicing.cli summary <path>", file=sys.stderr)
        return 2
    if len(args) < 2:
        print("usage: python -m invoicing.cli summary <path>", file=sys.stderr)
        return 2
    path = args[1]
    summary = monthly_summary(load_invoices(path))
    for month in sorted(summary):
        bucket = summary[month]
        print(f"{month} {bucket['count']} {bucket['total']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
