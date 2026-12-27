#!/usr/bin/env python3
"""Fill the controlled store (BINARY_SOURCE_HOME) from a folder that holds the originals.

Files are matched by content, so names and layout of the source folder do not matter. Only registered
controlled sources are copied. The store may not be inside this repository. Exit 1 if any is missing.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from parser import binary_sources  # noqa: E402


def build(source: Path, store: Path, registry: dict, root: Path = ROOT) -> list[str]:
    """Copy every controlled source found below ``source``; return the ids that were not found."""
    if not binary_sources.write_allowed(store, root):
        raise binary_sources.BinarySourceError("the store must be outside the repository")
    wanted = {row["sha256"]: row for row in registry.values() if row["class"] == "controlled"}
    sizes = {row["bytes"] for row in wanted.values()}
    for path in sorted(p for p in source.rglob("*") if p.is_file() and p.stat().st_size in sizes):
        row = wanted.pop(binary_sources.sha256_of(path), None)
        if row:
            target = store / row["sha256"] / Path(row["path"]).name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    return sorted(row["id"] for row in wanted.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="source", type=Path, required=True)
    parser.add_argument("--to", dest="store", type=Path, required=True)
    args = parser.parse_args(argv)
    missing = build(args.source, args.store, binary_sources.load_registry())
    print(f"BINARY_STORE={'INCOMPLETE' if missing else 'COMPLETE'} missing={missing}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
