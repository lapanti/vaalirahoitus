"""Command-line interface: download, import, report, finance, export."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path

from . import db, download, elections, query
from .report import election_report, format_report

DEFAULT_DB = Path("data/vaalirahoitus.sqlite")
DEFAULT_RAW = Path("data/raw")


def _elections(value: str) -> list[elections.Election]:
    if value == "all":
        return list(elections.ELECTIONS.values())
    return [elections.get(v) for v in value.split(",")]


def cmd_download(args) -> int:
    for e in _elections(args.election):
        download.download(e, args.raw_dir / e.code, refresh=args.refresh, log=lambda m: print(m, file=sys.stderr))
    return 0


def cmd_import(args) -> int:
    from .importer import import_election

    with closing(db.connect(args.db)) as con:
        for e in _elections(args.election):
            raw = args.raw_dir / e.code
            if args.offline:
                manifest = download.load_manifest(raw)
            else:
                manifest = download.download(e, raw, refresh=args.refresh, log=lambda m: print(m, file=sys.stderr))
            rep = import_election(con, e, raw, manifest)
            print(format_report(rep, list_unmatched=args.list_unmatched))
    return 0


def cmd_report(args) -> int:
    with closing(db.connect(args.db)) as con:
        imported = {code for (code,) in con.execute("SELECT code FROM election")}
        wanted = [e.code for e in _elections(args.election)]
        missing = [c for c in wanted if c not in imported]
        # "all" means every imported election; a code asked for by name must have been imported.
        if missing and (args.election != "all" or len(missing) == len(wanted)):
            print(f"error: not imported yet: {', '.join(missing)}; run `vaalirahoitus import` first", file=sys.stderr)
            return 2
        reps = [election_report(con, c) for c in wanted if c in imported]
        if args.json:
            print(json.dumps(reps, ensure_ascii=False, indent=2))
        else:
            print("\n\n".join(format_report(r) for r in reps))
    return 0


def cmd_finance(args) -> int:
    with closing(db.connect(args.db)) as con:
        try:
            res = query.finance(
                con, args.election, district=args.district, party=args.party, candidate=args.candidate,
                kind=args.kind, sort=args.sort, limit=args.limit, top_donors=args.top_donors,
            )
        except query.AreaNotFound as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(query.format_finance(res))
    return 0


def cmd_export(args) -> int:
    with closing(db.connect(args.db)) as con:
        if args.out:
            with open(args.out, "w", encoding="utf-8", newline="") as fh:
                n = query.export_csv(con, args.table, args.election, fh)
            print(f"wrote {n} rows to {args.out}", file=sys.stderr)
        else:
            query.export_csv(con, args.table, args.election, sys.stdout)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vaalirahoitus", description=__doc__)
    p.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"SQLite file (default {DEFAULT_DB})")
    p.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW, help=f"downloads (default {DEFAULT_RAW})")
    sub = p.add_subparsers(dest="cmd", required=True)
    codes = ", ".join(elections.ELECTIONS)

    s = sub.add_parser("download", help="fetch source files")
    s.add_argument("--election", required=True, help=f"{codes}, comma-separated, or all")
    s.add_argument("--refresh", action="store_true", help="re-download even if present")
    s.set_defaults(func=cmd_download)

    s = sub.add_parser("import", help="download (if needed) and import elections")
    s.add_argument("--election", required=True, help=f"{codes}, comma-separated, or all")
    s.add_argument("--refresh", action="store_true", help="re-download even if present")
    s.add_argument("--offline", action="store_true", help="use files already in --raw-dir only")
    s.add_argument("--list-unmatched", action="store_true", help="list every unmatched filing")
    s.set_defaults(func=cmd_import)

    s = sub.add_parser("report", help="match, link, coverage and consistency rates")
    s.add_argument("--election", required=True, help=f"{codes}, comma-separated, or all")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_report)

    s = sub.add_parser("finance", help="filings with totals and top donors")
    s.add_argument("--election", required=True, choices=list(elections.ELECTIONS))
    s.add_argument("--district", help="district, county or municipality: number, exact name, or a unique name prefix")
    s.add_argument("--party", help="party abbreviation as in the source, e.g. VIHR")
    s.add_argument("--candidate", help="part of the candidate's name")
    s.add_argument("--kind", choices=list(query.KIND_SOURCES), default="current",
                   help="current = final filing, else advance (default)")
    s.add_argument("--sort", choices=list(query.SORTS), default="total")
    s.add_argument("--limit", type=int)
    s.add_argument("--top-donors", type=int, default=3)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_finance)

    s = sub.add_parser("export", help="write a table as CSV")
    s.add_argument("--election", required=True, choices=list(elections.ELECTIONS))
    s.add_argument("--format", choices=["csv"], default="csv")
    s.add_argument("--table", choices=list(query.EXPORTS), default="current")
    s.add_argument("--out", type=Path, help="output file (default stdout)")
    s.set_defaults(func=cmd_export)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
