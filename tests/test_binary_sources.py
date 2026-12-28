"""Engines read one controlled copy by id, and its wording never reaches the output."""
import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
from docx import Document

from parser import binary_sources as bs
from parser.source_extractor import extract_document
from scripts import build_binary_store as store_builder
from scripts import parse_document_current as cli
from scripts import w101_source_feature_workers as w101

ROOT = Path(__file__).resolve().parents[1]
SECRET = "The Contractor shall deliver the zebrafinch manifold with a marmalade tolerance."


def make_docx(path, text=SECRET):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading("Periwinkle acceptance", level=1)
    doc.add_paragraph("3.4.1 " + text)
    doc.add_paragraph("OTC-12 FAT verification of the zebrafinch manifold.")
    doc.add_paragraph("DEL-03 Deliverable report on marmalade.")
    doc.save(path)
    return path


def entry(path, name="docs/a.docx", **changes):
    return {"id": "a", "document": "a", "class": "controlled", "path": name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), **changes}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv(bs.STORE_VARIABLE, raising=False)
    root = tmp_path / "repo"
    path = make_docx(root / "docs/a.docx")
    return root, path, {"a": entry(path)}


def test_tracked_copy_is_used_until_a_store_is_set(repo, tmp_path, monkeypatch):
    root, path, registry = repo
    assert bs.resolve("a", registry, root) == path
    stored = tmp_path / "store" / registry["a"]["sha256"] / "a.docx"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(path.read_bytes())
    path.unlink()
    monkeypatch.setenv(bs.STORE_VARIABLE, str(tmp_path / "store"))
    assert bs.resolve("a", registry, root) == stored


def test_resolve_fails_closed(repo, tmp_path, monkeypatch):
    root, path, registry = repo
    with pytest.raises(bs.BinarySourceError, match="unknown source"):
        bs.resolve("b", registry, root)
    path.write_bytes(b"changed")
    with pytest.raises(bs.BinarySourceError, match="do not match"):
        bs.resolve("a", registry, root)
    path.unlink()
    with pytest.raises(bs.BinarySourceError, match="no copy available"):
        bs.resolve("a", registry, root)
    monkeypatch.setenv(bs.STORE_VARIABLE, str(root / "store"))
    with pytest.raises(bs.BinarySourceError, match="outside the repository"):
        bs.resolve("a", registry, root)


def test_safe_projection_keeps_structure_and_no_wording(tmp_path):
    full = extract_document(make_docx(tmp_path / "a.docx"))
    safe = bs.safe_projection(full, "a")
    assert safe["counts"] == full["counts"] and safe["counts"]["rtm_requirements"] >= 1
    for group in bs.GROUPS:
        assert [row["id"] for row in safe[group]] == [row["id"] for row in full[group]]
        assert all(set(row) <= {*bs.SAFE_FIELDS, "word_count"} for row in safe[group])
    dump = json.dumps(safe).lower()
    assert not [w for w in ("zebrafinch", "marmalade", "periwinkle", "contractor") if w in dump]


def test_a_new_extractor_field_stays_out(tmp_path):
    full = extract_document(make_docx(tmp_path / "a.docx"))
    full["rtm_requirements"][0]["new_field"] = SECRET
    assert "zebrafinch" not in json.dumps(bs.safe_projection(full, "a"))


@pytest.fixture
def cli_repo(repo, monkeypatch):
    root, path, registry = repo
    monkeypatch.setattr(bs, "load_registry", lambda: registry)
    monkeypatch.setattr(bs, "resolve", lambda source, reg: path)
    return root, path


def test_controlled_source_is_safe_by_default_even_when_given_by_path(cli_repo, tmp_path):
    _, path = cli_repo
    renamed = tmp_path / "holiday.docx"
    renamed.write_bytes(path.read_bytes())
    for args in (["--source", "a"], [str(renamed)]):
        out = tmp_path / "out.json"
        assert cli.main([*args, "--output", str(out)]) == 0
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["text_withheld"] is True and "zebrafinch" not in out.read_text(encoding="utf-8")


def test_full_text_only_leaves_the_repository(cli_repo, tmp_path, capsys):
    out = tmp_path / "full.json"
    assert cli.main(["--source", "a", "--full-text", "--output", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "zebrafinch" in json.dumps(data) and data["source"] == "docs/a.docx"
    inside = ROOT / "out" / "never.json"
    with pytest.raises(SystemExit):
        cli.main(["--source", "a", "--full-text", "--output", str(inside)])
    assert not inside.exists() and "outside the repository" in capsys.readouterr().err


def test_an_unregistered_document_is_extracted_as_before(cli_repo, tmp_path):
    path, out = make_docx(tmp_path / "other.docx", SECRET + " Extra."), tmp_path / "other.json"
    assert cli.main([str(path), "--output", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == extract_document(path)


@pytest.mark.parametrize("args", [[], ["x.docx", "--source", "a"]])
def test_exactly_one_input_is_required(args):
    with pytest.raises(SystemExit):
        cli.main(args)


def test_registry_problems_are_named(repo):
    root, path, _ = repo
    registry = {"a": entry(path, **{"class": "sample"})}
    (root / "docs/b.docx").write_bytes(path.read_bytes())
    copy = {"b": entry(path, "docs/b.docx", id="b", **{"class": "sample"})}
    check = bs.registry_problems
    assert check(["docs/a.docx", "notes.md"], registry, root) == []
    assert "not registered" in check(["docs/a.docx", "docs/b.docx"], registry, root)[0]
    assert "identical to docs/a.docx" in check(["docs/a.docx", "docs/b.docx"], {**registry, **copy}, root)[0]
    assert "changed" in check(["docs/a.docx"], {"a": {**registry["a"], "sha256": "0" * 64}}, root)[0]
    assert "unknown class" in check([], {"a": {**registry["a"], "class": "x"}}, root)[0]
    both = {k: {**registry["a"], "id": k, "current": True} for k in ("a", "b")}
    assert "marked current" in check([], both, root)[0]


def test_a_controlled_or_renamed_document_may_not_be_tracked(repo):
    root, path, registry = repo
    assert "controlled; it may not be tracked" in bs.registry_problems(["docs/a.docx"], registry, root)[0]
    (root / "docs/notes.txt").write_bytes(path.read_bytes())
    (root / "docs/plain.txt").write_text("PK is a pair of letters", encoding="utf-8")
    found = bs.registry_problems(["docs/notes.txt", "docs/plain.txt", "docs/~$a.docx", "docs/x.emf"], registry, root)
    assert [line.split(":")[0] for line in found] == ["docs/notes.txt", "docs/x.emf", "docs/~$a.docx"]


def test_store_is_built_by_content_and_serves_the_engines(repo, tmp_path, monkeypatch):
    root, path, registry = repo
    registry["a"]["bytes"] = path.stat().st_size
    originals, store = tmp_path / "originals", tmp_path / "store"
    originals.mkdir()
    assert store_builder.build(originals, store, registry, root) == ["a"]
    (originals / "other name.docx").write_bytes(path.read_bytes())
    path.unlink()
    assert store_builder.build(originals, store, registry, root) == []
    monkeypatch.setenv(bs.STORE_VARIABLE, str(store))
    assert bs.resolve("a", registry, root).read_bytes() == (originals / "other name.docx").read_bytes()
    with pytest.raises(bs.BinarySourceError, match="outside the repository"):
        store_builder.build(originals, root / "store", registry, root)


def test_no_workflow_runs_on_its_own_with_a_controlled_source():
    """Controlled sources are not available to public CI, so such a job may only be started by hand."""
    controlled = {row["id"] for row in bs.load_registry().values() if row["class"] == "controlled"}
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        named = set(re.findall(r"--source[ =](\S+)", text)) & controlled
        assert not (named and re.search(r"^  (pull_request|push|schedule):", text, re.MULTILINE)), path.name


def test_duplicate_ids_are_refused(tmp_path):
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"sources": [{"id": "a"}, {"id": "a"}]}), encoding="utf-8")
    with pytest.raises(bs.BinarySourceError, match="duplicate source id"):
        bs.load_registry(path)


def test_w101_text_lane_publishes_the_digest_but_no_wording(tmp_path, monkeypatch, capsys):
    rows = [{"id": f"SRC-{i}", "description": f"{SECRET} {i}", "source_index": i} for i in range(757)]
    (tmp_path / "source.json").write_text(json.dumps({"rtm_requirements": rows}), encoding="utf-8")
    out = tmp_path / "text.json"
    monkeypatch.setattr("sys.argv", ["w101", "--extraction", str(tmp_path / "source.json"), "--lane", "text",
                                     "--output", str(out)])
    w101.main()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["text_withheld"] is True and "zebrafinch" not in out.read_text(encoding="utf-8")
    assert data["semantic"]["features"][756]["token_count"] == 12
    assert data["semantic_digest"] in capsys.readouterr().out


def test_every_tracked_binary_is_registered_once():
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True).stdout
    assert bs.registry_problems(tracked.decode("utf-8").split("\0"), bs.load_registry()) == []


def test_workflows_name_sources_by_id_and_upload_no_full_text():
    # W100 cannot run: triage/w100_canonical_722.json was never committed. Move it to --source with that fix.
    broken = {"w100-structural-reconciliation-workers.yml"}
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        if path.name in broken:
            continue
        text = path.read_text(encoding="utf-8")
        for line in re.findall(r"^.*parse_document_current\.py.*(?:\n.*--.*)*", text, re.MULTILINE):
            if "/" in line.replace("scripts/", "").split("--")[0] and "python scripts" in line:
                pytest.fail(f"{path.name}: use --source, not a path")
            if "--full-text" in line:
                assert "$RUNNER_TEMP/" in line, path.name
