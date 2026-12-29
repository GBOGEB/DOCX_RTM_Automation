"""Generic twins behave like their source for the engines and carry none of its content."""
import json
from pathlib import Path

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE

from parser import binary_sources as bs
from parser import generic_twin as gt
from parser.source_extractor import extract_document
from scripts import build_generic_twins as builder

ROOT = Path(__file__).resolve().parents[1]
TWINS = [row for row in bs.load_registry().values() if row["class"] == "generic"]


def make_source(path, extra=""):
    doc = Document()
    doc.core_properties.author = "Zebrafinch"
    for name in ("Acme Heading 3", "Acme body"):
        doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    doc.add_heading("7 Zebrafinch scope", level=1)
    doc.add_paragraph("7.2.9 The Contractor shall supply 73519 zebrafinch valves at 18 bar.")
    doc.add_paragraph("7.2.9.4 The valve must have a marmalade seal.")
    doc.add_paragraph("Marmalade detail", style="Acme Heading 3")
    doc.add_paragraph("(12) RTM-516 is required to pass the FAT.", style="Acme body")
    doc.add_paragraph("")
    doc.add_paragraph("---")
    doc.add_paragraph("OTC-31 SAT with DEL-08 dossier." + extra)
    doc.add_paragraph("Marmalade note.")
    doc.add_paragraph("Marmalade note.")
    doc.add_paragraph().add_run().add_picture(gt.io.BytesIO(gt.placeholder_png()))
    table = doc.add_table(rows=2, cols=3)
    for i, text in enumerate(("REQ-7.2", "Zebrafinch shall fit", "73519", "", "Marmalade report", "x")):
        table.cell(i // 3, i % 3).text = text
    doc.save(path)
    return path


@pytest.fixture
def pair(tmp_path):
    source, twin, twinner = make_source(tmp_path / "s.docx"), tmp_path / "t.docx", gt.Twinner()
    gt.build(source, twin, twinner)
    return source, twin, twinner


def test_both_extractors_see_the_same_shape(pair):
    builder.check(*pair)
    counts = extract_document(pair[1])["counts"]
    assert counts["rtm_requirements"] >= 4 and counts["otc_elements"] and counts["del_deliverables"]


def test_nothing_of_the_source_is_left(pair):
    _, twin, _ = pair
    with gt.zipfile.ZipFile(twin) as packed:
        everything = b" ".join(packed.read(name) for name in packed.namelist()).lower()
    for secret in (b"zebrafinch", b"marmalade", b"acme", b"valve", b"73519", b"7.2.9", b"rtm-516", b"otc-31"):
        assert secret not in everything
    assert gt.allow_list_problems(twin) == []


def test_the_same_word_is_not_always_replaced_by_the_same_word():
    twinner = gt.Twinner()
    replaced = {twinner.text(f"marmalade {'tail ' * n}").split()[0] for n in range(1, 40)}
    assert len(replaced) > 10


def test_equal_text_stays_equal_between_revisions(tmp_path):
    twinner, texts = gt.Twinner(), []
    for name, extra in (("a", ""), ("b", " Changed.")):
        source = make_source(tmp_path / f"{name}.docx", extra)
        gt.build(source, tmp_path / f"{name}-twin.docx", twinner)
        texts.append([p.text for p in Document(str(tmp_path / f"{name}-twin.docx")).paragraphs])
    assert sum(a != b for a, b in zip(*texts)) == 1


def test_numbers_keep_their_hierarchy_only():
    twinner = gt.Twinner()
    assert [twinner.number(n) for n in ("7", "7.2.9", "7.2.9.4", "3.1", "7.2.9")] == [
        "1", "1.1.1", "1.1.1.1", "2.1", "1.1.1"]


def test_the_build_is_reproducible(pair, tmp_path):
    gt.build(pair[0], tmp_path / "again.docx", gt.Twinner())
    assert (tmp_path / "again.docx").read_bytes() == pair[1].read_bytes()


def test_check_refuses_a_different_shape_and_foreign_words(pair, monkeypatch):
    source, twin, twinner = pair
    doc = Document(str(twin))
    doc.paragraphs[8].text = "zebrafinch"
    doc.save(twin)
    with pytest.raises(gt.TwinError, match="allow-list"):
        builder.check(source, twin, twinner)
    doc.add_paragraph("It shall fail.")
    doc.save(twin)
    with pytest.raises(gt.TwinError, match="direct extractor"):
        builder.check(source, twin, twinner)
    monkeypatch.setattr(gt, "shape", lambda *_: None)
    with pytest.raises(gt.TwinError, match="native extractor"):
        builder.check(source, twin, twinner)


def test_command_line_writes_compares_and_keeps_the_key_out(tmp_path, monkeypatch, capsys):
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    source = make_source(tmp_path / "s.docx")
    digest = bs.sha256_of(source)
    stored = tmp_path / "store" / digest / "s.docx"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(source.read_bytes())
    registry = root / "registry.json"
    registry.write_text(json.dumps({"sources": [
        {"id": "s", "class": "controlled", "path": "docs/s.docx", "sha256": digest},
        {"id": "g", "class": "generic", "twin_of": "s", "path": "data/g.docx", "bytes": 0, "sha256": ""},
    ]}), encoding="utf-8")
    monkeypatch.setenv(bs.STORE_VARIABLE, str(tmp_path / "store"))
    monkeypatch.setattr(bs, "REGISTRY", registry)
    monkeypatch.setattr(builder, "ROOT", root)
    assert builder.main([]) == 1
    assert builder.main(["--write", "--key", str(tmp_path / "key.json")]) == 0
    assert builder.main([]) == 0
    key = json.loads((tmp_path / "key.json").read_text(encoding="utf-8"))
    assert key["twin_to_real"]["1.1.1"] == "7.2.9" and key["documents"]["g"]["twin_of"] == "s"
    with pytest.raises(SystemExit):
        builder.main(["--key", str(ROOT / "key.json")])
    assert "outside the repository" in capsys.readouterr().err


def test_twins_are_tracked_and_hold_only_permitted_words():
    assert len(TWINS) == 8
    for row in TWINS:
        path = bs.ROOT / row["path"]
        assert bs.sha256_of(path) == row["sha256"], row["id"]
        assert gt.allow_list_problems(path) == [], row["id"]
        with gt.zipfile.ZipFile(path) as packed:
            media = [name for name in packed.namelist() if "media/" in name]
            assert all(packed.read(name) == gt.placeholder_png() for name in media), row["id"]
            assert not [n for n in packed.namelist() if "comments" in n or "embeddings" in n], row["id"]


@pytest.mark.parametrize("name, kind", [
    ("Normal", "Normal"), ("Heading 2", "Heading 2"), ("Heading Acme 2", "Heading 2 AA"),
    ("Acme Heading 4", "Generic heading 4 AA"), ("H1 Acme", "H1 1 AA"), ("Acme 7", "Generic body AA"),
])
def test_style_names_keep_only_their_role(name, kind):
    assert gt.generic_style(name, {}) == kind
