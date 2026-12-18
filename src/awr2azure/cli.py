from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .awr import parse_report
from .profile import Profile
from .sizing import Assumptions, load_catalog, size, to_markdown


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="awr2azure", description="Oracle workload -> Azure Database for PostgreSQL size + cost")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("parse", help="AWR report (.html or .txt) -> profile.json")
    pr.add_argument("report")
    pr.add_argument("-o", "--out", default="profile.json")

    co = sub.add_parser("collect", help="live Oracle (python-oracledb thin) -> profile.json")
    co.add_argument("--oracle-dsn", required=True, help="user/password@host:port/service")
    co.add_argument("--awr-days", type=int, help="use DBA_HIST (needs Diagnostics Pack license)")
    co.add_argument("--sample-seconds", type=int, default=30, help="fallback sample length if no metric history")
    co.add_argument("-o", "--out", default="profile.json")

    sz = sub.add_parser("size", help="profile.json (or an AWR report) -> recommendation")
    sz.add_argument("input", help="profile.json, or an AWR .html/.txt report")
    sz.add_argument("--db-size-gib", type=float, help="database size (AWR reports don't include it)")
    sz.add_argument("--ha", action="store_true", help="zone-redundant high availability (doubles cost)")
    sz.add_argument("--target-cpu", type=float, default=0.65)
    sz.add_argument("--peak-factor", type=float, default=1.5, help="multiplier when the input is an AWR average")
    sz.add_argument("--cpu-factor", type=float, default=1.0, help="Oracle->PostgreSQL CPU factor (test it)")
    sz.add_argument("--allow-burstable", action="store_true")
    sz.add_argument("--catalog", help="custom SKU/price catalog JSON")
    sz.add_argument("--out", default="out")
    args = ap.parse_args(argv)

    if args.cmd == "parse":
        p = parse_report(Path(args.report).read_text(errors="replace"))
        Path(args.out).write_text(p.to_json())
        print(p.to_json())
        return 0

    if args.cmd == "collect":
        import oracledb

        user, rest = args.oracle_dsn.split("/", 1)
        pwd, dsn = rest.split("@", 1)
        with oracledb.connect(user=user, password=pwd, dsn=dsn) as conn:
            from .collect import collect

            p = collect(conn, args.awr_days, args.sample_seconds)
        Path(args.out).write_text(p.to_json())
        print(p.to_json())
        return 0

    text = Path(args.input).read_text(errors="replace")
    p = Profile.from_json(text) if args.input.endswith(".json") else parse_report(text)
    if args.db_size_gib is not None:
        p.db_size_gib = args.db_size_gib
        p.notes = [n for n in p.notes if not n.startswith("db_size_gib")]
    a = Assumptions(target_cpu_util=args.target_cpu, peak_factor_for_averages=args.peak_factor,
                    cpu_engine_factor=args.cpu_factor, high_availability=args.ha, allow_burstable=args.allow_burstable)
    cat = load_catalog(args.catalog)
    try:
        r = size(p, a, cat)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    md = to_markdown(p, r, cat, a)
    (out / "sizing.md").write_text(md)
    (out / "sizing.json").write_text(json.dumps({"profile": asdict(p), "recommendation": asdict(r)}, indent=2))
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
