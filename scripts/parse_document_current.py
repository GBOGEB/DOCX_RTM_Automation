#!/usr/bin/env python3
"""Current direct-DOCX extraction entrypoint.

Produces source-structured JSON that can be passed to ``EnhancedParserEngine.parse_document``
as ``analysis_data``. This keeps lexical extraction separate from downstream compliance semantics.

Name a registered source with ``--source``. For a controlled source the output keeps the
structure and leaves the wording out. ``--full-text`` keeps it, and is refused inside the
repository. Any other DOCX path works as before.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from parser import binary_sources
from parser.source_extractor import extract_document


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", type=Path, nargs="?", help="DOCX path, for documents that are not registered")
    ap.add_argument("--source", help="source id from config/binary_sources.json")
    ap.add_argument("--full-text", action="store_true", help="keep the wording of a controlled source")
    ap.add_argument("--output", type=Path, help="JSON output path")
    args = ap.parse_args(argv)
    if (args.input is None) == (args.source is None):
        ap.error("give either a path or --source")

    registry = binary_sources.load_registry()
    path = binary_sources.resolve(args.source, registry) if args.source else args.input
    controlled = binary_sources.is_controlled(path, registry)
    output = args.output or Path("output") / f"{path.stem}_source_extraction.json"
    if controlled and args.full_text and not binary_sources.write_allowed(output):
        ap.error("full text of a controlled source can only be written outside the repository")

    result = extract_document(path)
    if args.source:
        # The registered name, so the result does not depend on where the bytes were found.
        result["source"] = registry[args.source]["path"]
    if controlled and not args.full_text:
        result = binary_sources.safe_projection(result, args.source or path.stem)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result["counts"], sort_keys=True))
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
