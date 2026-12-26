import hashlib
import json
from pathlib import Path

import pytest

from scripts.reconcile_source_to_canonical_rtm import load_canonical, main, reconcile


def test_exact_text_and_unmatched_are_separated(tmp_path: Path):
    canonical_path = tmp_path / "canonical.json"
    canonical_path.write_text(json.dumps({
        "records": [
            {"controlled_id": "RTM-001", "statement": "The QPS shall provide redundant links.", "source_locator": "p1"},
            {"controlled_id": "RTM-002", "statement": "The Contractor shall provide a dossier.", "source_locator": "p2"},
        ]
    }), encoding="utf-8")
    canonical, _ = load_canonical(canonical_path, "TEST")
    extraction = {"rtm_requirements": [
        {"id": "SRC-4.1", "description": "The QPS shall provide redundant links.", "source_clause": "4.1"},
        {"id": "SRC-4.2", "description": "Different wording.", "source_clause": "4.2"},
    ]}
    receipt = reconcile(extraction, canonical)
    assert receipt["counts"]["EXACT_TEXT"] == 1
    assert receipt["counts"]["UNMATCHED"] == 1
    assert receipt["results"][0]["canonical_candidates"] == ["RTM-001"]
    assert receipt["results"][1]["promotion_allowed"] is False


def test_production_rejects_non_722_fixture(tmp_path: Path):
    p = tmp_path / "canonical.json"
    p.write_text(json.dumps({"metadata": {
        "rtm_semantic_sha256": "a" * 64,
        "workbook_sha256": "b" * 64,
    }, "records": [{"controlled_id": "RTM-001", "statement": "x"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="denominator must be 722"):
        load_canonical(p, "PRODUCTION")


def test_source_clause_never_manufactures_canonical_id():
    canonical = [{"id": "RTM-001", "statement": "Canonical statement", "locator": "p1", "norm": "canonical statement"}]
    receipt = reconcile({"rtm_requirements": [{
        "id": "SRC-4.2.1",
        "source_clause": "4.2.1",
        "description": "Not the canonical statement",
    }]}, canonical)
    row = receipt["results"][0]
    assert row["canonical_candidates"] == []
    assert row["promotion_allowed"] is False


def governed_export(count: int = 722, **metadata) -> dict:
    meta = {"rtm_semantic_sha256": "a" * 64, "workbook_sha256": "b" * 64, **metadata}
    return {
        "metadata": meta,
        "records": [
            {"controlled_id": f"RTM-{i:03d}", "statement": f"Requirement number {i}"}
            for i in range(1, count + 1)
        ],
    }


def write(path: Path, data) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_production_accepts_the_full_governed_export(tmp_path: Path):
    rows, meta = load_canonical(write(tmp_path / "c.json", governed_export()), "PRODUCTION")
    assert len(rows) == 722
    assert meta["workbook_sha256"] == "b" * 64


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("rtm_semantic_sha256", "missing valid RTM semantic SHA256"),
        ("workbook_sha256", "missing valid source/workbook SHA256"),
    ],
)
def test_production_rejects_missing_identity_hashes(tmp_path: Path, field: str, message: str):
    path = write(tmp_path / "c.json", governed_export(**{field: "not-a-hash"}))
    with pytest.raises(ValueError, match=message):
        load_canonical(path, "PRODUCTION")


def test_production_rejects_a_gap_even_when_the_count_is_722(tmp_path: Path):
    data = governed_export()
    data["records"][100]["controlled_id"] = "RTM-900"
    with pytest.raises(ValueError, match="not contiguous.*RTM-101.*RTM-900"):
        load_canonical(write(tmp_path / "c.json", data), "PRODUCTION")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"records": "RTM-001"}, "records/rows list"),
        ([{"id": "REQ-1", "statement": "x"}], "invalid canonical RTM id"),
        ([{"id": "RTM-001", "statement": "x"}] * 2, "duplicate canonical RTM id"),
        ([{"id": "RTM-001", "statement": "  "}], "empty canonical statement"),
    ],
)
def test_malformed_canonical_rows_are_rejected(tmp_path: Path, data, message: str):
    with pytest.raises(ValueError, match=message):
        load_canonical(write(tmp_path / "c.json", data), "TEST")


def test_explicit_ids_bind_and_ambiguous_text_stays_unbound():
    canonical = [
        {"id": "RTM-001", "statement": "Same text", "locator": "", "norm": "same text"},
        {"id": "RTM-002", "statement": "Same text", "locator": "", "norm": "same text"},
    ]
    receipt = reconcile({"rtm_requirements": [
        {"id": "RTM-002", "description": "anything"},
        {"id": "RTM-999", "description": "Same text"},
        {"id": "SRC-1", "description": "Same  TEXT"},
    ]}, canonical)
    assert [r["match_method"] for r in receipt["results"]] == ["EXPLICIT_ID", "UNMATCHED", "AMBIGUOUS"]
    assert [r["promotion_allowed"] for r in receipt["results"]] == [True, False, False]
    assert receipt["counts"]["canonical_unmatched"] == 1


@pytest.mark.parametrize("mode", ["TEST", "PRODUCTION"])
def test_command_line_receipt_binds_its_inputs(tmp_path: Path, monkeypatch, mode: str):
    extraction = write(tmp_path / "e.json", {"rtm_requirements": [
        {"id": "SRC-1", "description": "Requirement number 7"},
    ]})
    canonical = write(tmp_path / "c.json", governed_export())
    output = tmp_path / "new" / "receipt.json"
    monkeypatch.setattr("sys.argv", [
        "reconcile", "--extraction", str(extraction), "--canonical", str(canonical),
        "--output", str(output), "--mode", mode,
    ])
    assert main() == 0
    receipt = json.loads(output.read_text(encoding="utf-8"))
    assert receipt["results"][0]["canonical_candidates"] == ["RTM-007"]
    assert receipt["inputs"]["canonical_file_sha256"] == hashlib.sha256(canonical.read_bytes()).hexdigest()
    assert receipt.get("production_credit_allowed", "unset") == (False if mode == "TEST" else "unset")
