"""Build a generic twin of a controlled document: same shape, none of its content.

The engines depend on order, headings, numbering, identifiers, tables and a few trigger
words such as "shall" or "FAT". A twin keeps those. Every other word comes from a fixed
word list and is chosen by position, not by the word it replaces, so nothing can be
decoded from it. Clause and identifier numbers are renumbered. Pictures become one
placeholder. Comments, tracked changes, embedded drawings and metadata are not carried over.

The same source text gives the same twin text in every document, so comparing two
revisions still works. ``allow_list_problems`` proves a twin holds only permitted words
and needs no source, so it runs in public CI.
"""
from __future__ import annotations

import io
import random
import re
import struct
import zipfile
import zlib
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.shared import Pt

from parser.source_extractor import (
    DEL_ID, DELIVERABLE_WORDS, OTC_ID, REQUIREMENT_WORDS, RTM_ID, SOURCE_CLAUSE, TEST_WORDS,
)

WORDS = (
    "amber angle apple arrow autumn basket beacon birch blanket border bottle branch bridge bright "
    "bronze brush bucket button candle canvas carpet castle cedar circle cloud clover copper corner "
    "cotton cradle crystal curtain dahlia dancer desert diamond dragon eagle early earth ember "
    "evening fabric falcon feather fiddle finger flame flower forest fountain garden gentle ginger "
    "golden granite grass guitar hammer harbor harvest hazel hollow honey island ivory jacket jasmine "
    "journey kettle kitten ladder lantern laurel lemon lily linen little lotus maple marble meadow "
    "mellow melody mirror morning mosaic mountain nectar needle northern ocean olive orange orchard "
    "otter paper parcel pebble pepper pigeon pillow planet pocket poppy purple quarry quiet rabbit "
    "raven ribbon river rocket saddle saffron sailor scarlet shadow silver simple singer spring "
    "squirrel stone summer sunny table teapot thistle thunder timber tulip velvet village violet "
    "walnut willow window winter wooden yellow"
).split()
NUMBER = "XX"
TRIGGERS = (REQUIREMENT_WORDS, TEST_WORDS, DELIVERABLE_WORDS)
IDENTIFIERS = (RTM_ID, OTC_ID, DEL_ID)
LEADING_NUMBER = re.compile(r"^\s*\(?(\d+(?:\.\d+)*)(?=[.)]+\s|\)\s)")
DOTTED = re.compile(r"\d+(?:\.\d+)*")
EPOCH = (2000, 1, 1, 0, 0, 0)


class TwinError(RuntimeError):
    """The twin does not behave like its source."""


def clean(text: str) -> str:
    return " ".join(text.split())


class Twinner:
    """Turns texts into generic ones; share one instance between revisions of a document."""

    def __init__(self, seed: int = 2026) -> None:
        self.seed = seed
        self.texts: dict[str, str] = {}
        self.numbers: dict[tuple[str, ...], str] = {}
        self.children: dict[tuple[str, ...], int] = {}

    def number(self, dotted: str) -> str:
        """Renumber by first appearance, keeping the hierarchy."""
        out, path = [], ()
        for part in dotted.split("."):
            child = (*path, part)
            if child not in self.numbers:
                self.children[path] = self.children.get(path, 0) + 1
                self.numbers[child] = str(self.children[path])
            out.append(self.numbers[child])
            path = child
        return ".".join(out)

    def text(self, source: str) -> str:
        source = clean(source)
        if source and source not in self.texts:
            self.texts[source] = self._generic(source, len(self.texts))
        return self.texts.get(source, "")

    def _generic(self, source: str, ordinal: int) -> str:
        pick = random.Random(self.seed * 1_000_003 + ordinal)  # nosec B311 - word choice, not security
        kept: list[tuple[int, int, str]] = []
        lead = SOURCE_CLAUSE.match(source) or LEADING_NUMBER.match(source)
        if lead:
            start, end = lead.span(1)
            closing = re.match(r"[.)]+", source[end:])
            tail = closing.group(0) if closing else ""
            kept.append((0, end + len(tail), source[:start] + self.number(lead.group(1)) + tail))
        for pattern in IDENTIFIERS:
            for match in pattern.finditer(source):
                kept.append((*match.span(), DOTTED.sub(lambda m: self.number(m.group(0)), match.group(0))))
        for pattern in TRIGGERS:
            kept += [(*match.span(), match.group(0)) for match in pattern.finditer(source)]
        out, position = [], 0
        for start, end, text in sorted(kept):
            if start < position:
                continue
            out += self._filler(source[position:start], pick) + [text]
            position = end
        # Text without a single word still counts as a block for the engines.
        return " ".join(out + self._filler(source[position:], pick)) or "-"

    @staticmethod
    def _filler(gap: str, pick: random.Random) -> list[str]:
        tokens = [token for token in gap.split() if re.search(r"\w", token)]
        return [NUMBER if re.search(r"\d", token) else pick.choice(WORDS) for token in tokens]


def generic_style(name: str, seen: dict[str, str]) -> str:
    """A neutral style name that the engines classify the same way."""
    if re.fullmatch(r"Heading [1-9]|Normal", name):
        return name
    if name not in seen:
        digit = re.search(r"\d+", name)
        level = f" {digit.group(0)}" if digit else ""
        ordinal = chr(ord("A") + len(seen) // 26) + chr(ord("A") + len(seen) % 26)
        low = name.lower()
        kind = "Heading" if name.startswith("Heading") else "Generic heading" if "heading" in low else (
            low[:2].upper() if low.startswith(("h1", "h2")) else "Generic body")
        seen[name] = f"{kind}{level if 'body' not in kind else ''} {ordinal}"
    return seen[name]


def placeholder_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + b"\xc8" * 16 for _ in range(16))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def build(source: Path, target: Path, twinner: Twinner) -> None:
    """Write the twin of ``source``. The bytes depend only on the sources and the seed."""
    original, twin = Document(str(source)), Document()
    styles: dict[str, str] = {}

    def add_paragraph(paragraph: Any) -> None:
        name = generic_style(paragraph.style.name if paragraph.style else "Normal", styles)
        if name not in twin.styles:
            twin.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        added = twin.add_paragraph(twinner.text(paragraph.text), style=name)
        for _ in paragraph._p.xpath(".//w:drawing | .//w:pict"):
            added.add_run().add_picture(io.BytesIO(placeholder_png()), width=Pt(16))

    for block in original.iter_inner_content():
        if hasattr(block, "rows"):
            rows = [[cell.text for cell in row.cells] for row in block.rows]
            table = twin.add_table(rows=len(rows), cols=max((len(row) for row in rows), default=1))
            for r, row in enumerate(rows):
                cells = table.rows[r].cells
                for c, text in enumerate(row):
                    cells[c].text = twinner.text(text)
        else:
            add_paragraph(block)

    props = twin.core_properties
    props.author = props.last_modified_by = "generic twin"
    props.title, props.comments, props.revision = "Generic twin", "Synthetic. Not a source document.", 1
    props.created = props.modified = datetime(*EPOCH)
    buffer = io.BytesIO()
    twin.save(buffer)
    with zipfile.ZipFile(buffer) as packed, zipfile.ZipFile(target, "w") as out:
        for name in sorted(packed.namelist()):
            info = zipfile.ZipInfo(name, EPOCH)
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o600 << 16
            out.writestr(info, packed.read(name), compresslevel=9)


def document_texts(path: Path) -> Iterable[str]:
    document = Document(str(path))
    for paragraph in document.paragraphs:
        yield paragraph.text
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                yield cell.text


def allow_list_problems(path: Path) -> list[str]:
    """Words in a twin that are neither from the word list nor a permitted trigger or number."""
    allowed = {*WORDS, NUMBER.lower()}
    found: set[str] = set()
    for text in document_texts(path):
        for pattern in (*IDENTIFIERS, *TRIGGERS):
            text = pattern.sub(" ", text)
        text = re.sub(r"^\s*\(?\d+(?:\.\d+)*[.)]*(?=\s|$)", " ", text)
        found |= {word for word in re.findall(r"\w+", text.lower()) if word not in allowed}
    return sorted(found)


def shape(extraction: dict[str, Any], twinner: Twinner | None = None) -> dict[str, Any]:
    """Everything the engines take from a document except its wording, in comparable form."""
    def number(value: str | None) -> str | None:
        return DOTTED.sub(lambda m: twinner.number(m.group(0)), value) if value and twinner else value

    out: dict[str, Any] = {"counts": extraction["counts"]}
    for group in ("sections", "rtm_requirements", "otc_elements", "del_deliverables"):
        out[group] = [{
            "id": row["id"] if "-AUTO-" in row["id"] or group == "sections" else number(row["id"]),
            "source_clause": number(row["source_clause"]),
            "canonical_id_state": row.get("canonical_id_state"),
            "source_kind": row["source_kind"],
            "source_index": row["source_index"],
        } for row in extraction[group]]
    return out
