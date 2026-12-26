#!/usr/bin/env python3
"""Check a coverage JSON report against config/domain_coverage.ini.

Coverage leaves out a file that no test imports, which would raise the total. So
every listed file must be in the report, and each must reach a floor of its own.
"""
from __future__ import annotations

import configparser
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "domain_coverage.ini"
FILE_FLOOR = 65.0


def listed_files(config: Path = CONFIG) -> list[str]:
    parser = configparser.ConfigParser()
    parser.read(config, encoding="utf-8")
    return parser["run"]["include"].split()


def problems(report: dict, files: list[str], total_floor: float) -> list[str]:
    if not files:
        return ["no files are listed"]
    if not report.get("meta", {}).get("branch_coverage"):
        return ["the report has no branch coverage"]
    measured = {Path(name).as_posix(): row["summary"] for name, row in report["files"].items()}
    out = [f"{name}: not measured" for name in files if name not in measured]
    out += [f"{name}: measured but not listed" for name in sorted(set(measured) - set(files))]
    for name in files:
        percent = measured.get(name, {}).get("percent_covered", 100.0)
        if percent < FILE_FLOOR:
            out.append(f"{name}: {percent:.1f}% is below {FILE_FLOOR}%")
    total = report["totals"]["percent_covered"]
    if total < total_floor:
        out.append(f"total: {total:.1f}% is below {total_floor}%")
    return out


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: check_domain_coverage.py COVERAGE.json", file=sys.stderr)
        return 2
    parser = configparser.ConfigParser()
    parser.read(CONFIG, encoding="utf-8")
    report = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    bad = problems(report, listed_files(), parser["report"].getfloat("fail_under"))
    for line in bad:
        print(f"::error title=Domain coverage::{line}")
    if not bad:
        print(f"domain coverage OK: {report['totals']['percent_covered']:.1f}% over {len(report['files'])} files")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
