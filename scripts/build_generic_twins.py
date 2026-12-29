#!/usr/bin/env python3
"""Build the generic twins of the controlled documents. Needs BINARY_SOURCE_HOME.

Every twin is checked against its source with both extractors before it is written, and
must pass the word allow-list. The key that links twin numbers to real ones is written
only where --key points, which must be outside this public repository.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from parser import binary_sources, generic_twin  # noqa: E402
from parser.source_extractor import extract_document  # noqa: E402
from src.extractors.extract_master_docx import extract_from_docx  # noqa: E402


def native_shape(path: Path, twinner: generic_twin.Twinner | None = None) -> list[tuple]:
    def number(value: str) -> str:
        return twinner.number(value) if value and twinner else value

    return [(number(r["listnum"]), bool(r["listnum_heading"]), len(r["section_path"]), r["page_approx"])
            for r in extract_from_docx(path)]


def check(source: Path, twin: Path, twinner: generic_twin.Twinner) -> None:
    if generic_twin.shape(extract_document(source), twinner) != generic_twin.shape(extract_document(twin)):
        raise generic_twin.TwinError(f"{twin.name}: the direct extractor sees a different document")
    if native_shape(source, twinner) != native_shape(twin):
        raise generic_twin.TwinError(f"{twin.name}: the native extractor sees a different document")
    words = generic_twin.allow_list_problems(twin)
    if words:
        raise generic_twin.TwinError(f"{twin.name}: {len(words)} words are not on the allow-list")


def build_all(registry: dict, target: Path, twinner: generic_twin.Twinner, root: Path = ROOT) -> dict[str, dict]:
    """Twin every registry row that names a ``twin_of``; return the new rows by id."""
    rows = {}
    for row in (r for r in registry.values() if r.get("twin_of")):
        source, path = binary_sources.resolve(row["twin_of"], registry, root), target / Path(row["path"]).name
        generic_twin.build(source, path, twinner)
        check(source, path, twinner)
        rows[row["id"]] = {**row, "bytes": path.stat().st_size, "sha256": binary_sources.sha256_of(path)}
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="replace the tracked twins; default is to compare")
    parser.add_argument("--key", type=Path, help="where to write the private key (outside this repository)")
    args = parser.parse_args(argv)
    if args.key and not binary_sources.write_allowed(args.key):
        parser.error("the key links twins to controlled documents; write it outside the repository")
    data = json.loads(binary_sources.REGISTRY.read_text(encoding="utf-8"))
    registry = {row["id"]: row for row in data["sources"]}
    twinner = generic_twin.Twinner()
    with tempfile.TemporaryDirectory() as folder:
        rows = build_all(registry, Path(folder), twinner)
        stale = [i for i, row in rows.items() if row != registry[i]]
        if args.write:
            for row in rows.values():
                (ROOT / row["path"]).parent.mkdir(parents=True, exist_ok=True)
                (ROOT / row["path"]).write_bytes((Path(folder) / Path(row["path"]).name).read_bytes())
            data["sources"] = [rows.get(row["id"], row) for row in data["sources"]]
            binary_sources.REGISTRY.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if args.key:
        numbers = {".".join(real): twinner.number(".".join(real)) for real in list(twinner.numbers)}
        key = {"schema": "generic-twin-key/v1", "twin_to_real": {twin: real for real, twin in numbers.items()},
               "documents": {i: {"twin_of": r["twin_of"], "twin_sha256": r["sha256"]} for i, r in rows.items()}}
        args.key.write_text(json.dumps(key, indent=1) + "\n", encoding="utf-8")
    print(f"GENERIC_TWINS={'WRITTEN' if args.write else 'STALE' if stale else 'CURRENT'} count={len(rows)} stale={stale}")
    return 1 if stale and not args.write else 0


if __name__ == "__main__":
    sys.exit(main())
