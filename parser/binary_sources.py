"""One controlled copy per binary, and safe output for the engines that read it.

Engines ask for a source by id, never by path. ``config/binary_sources.json`` holds
the id, hash and class of every tracked binary. ``resolve`` returns verified bytes:
from the store named by ``BINARY_SOURCE_HOME`` when it is set, otherwise from the
tracked copy. The store is laid out as ``<sha256>/<file name>`` and must be outside
this repository, so removing a tracked copy later changes no engine.

A ``controlled`` source may be read in full, but its wording may not be written into
the repository or uploaded. ``safe_projection`` keeps the structure and drops the text.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "config" / "binary_sources.json"
STORE_VARIABLE = "BINARY_SOURCE_HOME"
CLASSES = {"controlled", "sample", "generated"}
BINARY_SUFFIXES = {
    ".doc", ".docx", ".docm", ".pdf", ".ppt", ".pptx", ".pptm", ".xls", ".xlsx", ".xlsm",
    ".vsd", ".vsdx", ".zip", ".7z", ".rar", ".tar", ".tgz", ".gz",
}
GROUPS = ("sections", "rtm_requirements", "otc_elements", "del_deliverables")
# Allow-list: a field added to the extractor later stays out until someone adds it here.
SAFE_FIELDS = ("id", "canonical_id_state", "source_clause", "source_kind", "source_index")


class BinarySourceError(RuntimeError):
    """The source is unknown, missing or not the registered bytes."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_registry(path: Path = REGISTRY) -> dict[str, dict[str, Any]]:
    rows = json.loads(path.read_text(encoding="utf-8"))["sources"]
    registry = {row["id"]: row for row in rows}
    if len(registry) != len(rows):
        raise BinarySourceError("duplicate source id in the registry")
    return registry


def _inside(path: Path, root: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


def resolve(source_id: str, registry: dict[str, dict[str, Any]] | None = None, root: Path = ROOT) -> Path:
    """Path to the registered bytes of ``source_id``; fails closed on any mismatch."""
    registry = load_registry() if registry is None else registry
    if source_id not in registry:
        raise BinarySourceError(f"unknown source {source_id!r}; known: {', '.join(sorted(registry))}")
    entry = registry[source_id]
    store = os.environ.get(STORE_VARIABLE)
    if store:
        if _inside(Path(store), root):
            raise BinarySourceError(f"{STORE_VARIABLE} must be outside the repository")
        path = Path(store) / entry["sha256"] / Path(entry["path"]).name
    else:
        path = root / entry["path"]
    if not path.is_file():
        raise BinarySourceError(f"{source_id}: no copy available; set {STORE_VARIABLE} to the controlled store")
    if sha256_of(path) != entry["sha256"]:
        raise BinarySourceError(f"{source_id}: the bytes do not match the registry")
    return path


def is_controlled(path: Path, registry: dict[str, dict[str, Any]] | None = None) -> bool:
    """True when these bytes are a controlled source, whatever the file is called."""
    registry = load_registry() if registry is None else registry
    digest = sha256_of(path)
    return any(row["sha256"] == digest and row["class"] == "controlled" for row in registry.values())


def safe_projection(extraction: dict[str, Any], source_id: str) -> dict[str, Any]:
    """Structure of an extraction without its wording."""
    safe: dict[str, Any] = {"source": source_id, "text_withheld": True, "counts": dict(extraction["counts"])}
    for group in GROUPS:
        rows = []
        for row in extraction[group]:
            item = {key: row[key] for key in SAFE_FIELDS if key in row}
            text = row.get("description") or row.get("objective") or row.get("title") or ""
            item["word_count"] = len(text.split())
            rows.append(item)
        safe[group] = rows
    for key in ("crosswalk_boundary", "classification_boundary"):
        safe[key] = extraction[key]
    return safe


def write_allowed(output: Path, root: Path = ROOT) -> bool:
    """Full text of a controlled source may only be written outside the repository."""
    return not _inside(output, root)


def registry_problems(tracked: list[str], registry: dict[str, dict[str, Any]], root: Path = ROOT) -> list[str]:
    """Reasons the tracked binaries and the registry disagree."""
    by_path = {row["path"]: row for row in registry.values()}
    problems, seen = [], {}
    for name in sorted(n for n in tracked if Path(n).suffix.lower() in BINARY_SUFFIXES):
        row = by_path.get(name)
        if row is None:
            problems.append(f"{name}: not registered; keep binaries in the controlled store, not in this repository")
            continue
        digest = sha256_of(root / name)
        if digest != row["sha256"]:
            problems.append(f"{name}: changed; a new revision needs its own entry in the controlled store")
        if digest in seen:
            problems.append(f"{name}: identical to {seen[digest]}")
        seen.setdefault(digest, name)
    current: dict[str, str] = {}
    for source_id, row in registry.items():
        if row["class"] not in CLASSES:
            problems.append(f"{source_id}: unknown class {row['class']!r}")
        document = row.get("document")
        if row.get("current"):
            if document in current:
                problems.append(f"{document}: both {current[document]} and {source_id} are marked current")
            current[document] = source_id
    return problems
