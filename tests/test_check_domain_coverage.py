import json

from scripts.check_domain_coverage import ROOT, listed_files, main, problems


def report(branch=True, total=90.0, **files):
    return {
        "meta": {"branch_coverage": branch},
        "files": {f"{n}.py": {"summary": {"percent_covered": p}} for n, p in files.items()},
        "totals": {"percent_covered": total},
    }


def test_a_complete_report_passes():
    assert problems(report(a=90.0, b=70.0), ["a.py", "b.py"], 80.0) == []


def test_every_gap_is_reported():
    found = problems(report(total=79.9, a=64.9, c=99.0), ["a.py", "b.py"], 80.0)
    assert found == [
        "b.py: not measured",
        "c.py: measured but not listed",
        "a.py: 64.9% is below 65.0%",
        "total: 79.9% is below 80.0%",
    ]
    assert problems(report(branch=False, a=99.0), ["a.py"], 80.0) == ["the report has no branch coverage"]
    assert problems(report(a=99.0), [], 80.0) == ["no files are listed"]


def test_listed_files_exist():
    files = listed_files()
    assert len(files) == len(set(files)) >= 20
    assert [name for name in files if not (ROOT / name).is_file()] == []


def test_command_line_result(tmp_path, capsys):
    path = tmp_path / "coverage.json"
    good = {name[:-3]: 90.0 for name in listed_files()}
    path.write_text(json.dumps(report(**good)), encoding="utf-8")
    assert main([str(path)]) == 0
    path.write_text(json.dumps(report(total=10.0, **good)), encoding="utf-8")
    assert main([str(path)]) == 1
    assert "total: 10.0%" in capsys.readouterr().out
    assert main([]) == 2
