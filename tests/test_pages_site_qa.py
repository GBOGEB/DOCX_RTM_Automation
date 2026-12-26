"""tools/pages_site_qa.py: only the exact bundle passes, and every live file is compared."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("pages_site_qa", ROOT / "tools" / "pages_site_qa.py")
qa = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(qa)
SHA = "a" * 40
LIVE = "https://site.invalid/DOCX_RTM_Automation/"


def make(tmp_path, extra_files=0):
    site = tmp_path / "site"
    (site / "docs").mkdir(parents=True)
    links = "<a href='CHANGELOG.html'>c</a><a href='docs/'>folder</a><a href='#x'>x</a><a href='https://github.com/a/b'>g</a>"
    (site / "index.html").write_text(links, encoding="utf-8")
    (site / "CHANGELOG.html").write_text("changes", encoding="utf-8")
    for i in range(extra_files):
        (site / "docs" / f"{i:03d}.txt").write_text(str(i), encoding="utf-8")
    return site, seal(site)


def seal(site):
    files = {p.relative_to(site).as_posix(): qa.sha256(p.read_bytes()) for p in site.rglob("*") if p.is_file() and p.name != qa.MANIFEST}
    body = json.dumps({"source_git_sha": SHA, "files": files}).encode()
    (site / qa.MANIFEST).write_bytes(body)
    return hashlib.sha256(body).hexdigest()


def serve(site, monkeypatch, wrong=()):
    asked = []

    def fake(url):
        name = url[len(LIVE):].split("?")[0]
        asked.append(name)
        return b"stale" if name in wrong else (site / name).read_bytes()

    monkeypatch.setattr(qa, "fetch", fake)
    monkeypatch.setattr(qa.time, "sleep", lambda s: None)
    return asked


@pytest.fixture
def no_browser(monkeypatch):
    opened = []

    def fake(base, pages, out_dir, offline):
        opened.append((base, pages, offline))
        return [{"page": p} for p in pages], [], []

    monkeypatch.setattr(qa, "browser_check", fake)
    return opened


def test_exact_bundle_passes_and_opens_entry_and_linked_pages(tmp_path, no_browser):
    site, digest = make(tmp_path)
    out = qa.run("bundle", site, digest, SHA, tmp_path)
    assert out["status"] == "PASS", out["errors"]
    base, pages, offline = no_browser[0]
    assert base.startswith("http://127.0.0.1:") and base.endswith(qa.BASE_PATH) and offline
    assert pages == ["CHANGELOG.html", "index.html"]
    assert out["folder_links_that_only_work_on_github"] == ["docs/"]


@pytest.mark.parametrize("change, message", [
    (lambda s: (s / "CHANGELOG.html").unlink(), "missing or a link: CHANGELOG.html"),
    (lambda s: (s / "late.txt").write_text("x", encoding="utf-8"), "not in the manifest: late.txt"),
    (lambda s: (s / "index.html").write_text("x", encoding="utf-8"), "changed after the build: index.html"),
])
def test_altered_bundle_fails_and_is_not_opened(tmp_path, no_browser, change, message):
    site, digest = make(tmp_path)
    change(site)
    out = qa.run("bundle", site, digest, SHA, tmp_path)
    assert out["status"] == "FAIL" and out["errors"] == [message] and no_browser == []


def test_wrong_digest_other_commit_empty_or_missing_manifest_fail(tmp_path, no_browser):
    site, digest = make(tmp_path)
    assert "digest differs" in qa.run("bundle", site, "0" * 64, SHA, tmp_path)["errors"][0]
    assert "another commit" in qa.run("bundle", site, digest, "b" * 40, tmp_path)["errors"][0]
    body = json.dumps({"source_git_sha": SHA, "files": {}}).encode()
    (site / qa.MANIFEST).write_bytes(body)
    assert "lists no files" in qa.run("bundle", site, qa.sha256(body), SHA, tmp_path)["errors"][0]
    (site / qa.MANIFEST).unlink()
    assert qa.run("bundle", site, digest, SHA, tmp_path)["status"] == "FAIL"
    assert no_browser == []


def test_live_compares_every_file_not_a_sample(tmp_path, monkeypatch, no_browser):
    site, digest = make(tmp_path, extra_files=150)
    asked = serve(site, monkeypatch)
    out = qa.run("live", site, digest, SHA, tmp_path, LIVE)
    assert out["status"] == "PASS", out["errors"]
    assert out["files_compared"] == 153 and len(set(asked)) == 153
    assert no_browser[0][0] == LIVE and no_browser[0][2] is False


def test_one_stale_live_file_far_down_the_list_fails(tmp_path, monkeypatch, no_browser):
    site, digest = make(tmp_path, extra_files=150)
    asked = serve(site, monkeypatch, wrong={"docs/149.txt"})
    out = qa.run("live", site, digest, SHA, tmp_path, LIVE)
    assert out["errors"] == ["live file differs or is missing: docs/149.txt"] and no_browser == []
    assert asked.count("docs/149.txt") == 6 and asked.count("docs/001.txt") == 1  # only the wrong one is retried


def test_unreachable_site_fails(tmp_path, monkeypatch, no_browser):
    site, digest = make(tmp_path)
    monkeypatch.setattr(qa, "fetch", lambda url: None)
    monkeypatch.setattr(qa.time, "sleep", lambda s: None)
    assert qa.run("live", site, digest, SHA, tmp_path, LIVE)["error_count"] == 3


def test_links_resolve_or_are_reported():
    files = dict.fromkeys(["index.html", "CHANGELOG.html", "main.py", "a/index.html"], "")
    html = "".join(f"<a href='{x}'>l</a>" for x in ("CHANGELOG", "main.py", "a/", "release/", "/other/", "gone.html", "mailto:x@y"))
    pages, folders, broken = qa.entry_links(html, files)
    assert pages == ["CHANGELOG.html", "a/index.html"] and folders == ["release/"]
    assert broken == ["/other/", "gone.html"]


def test_live_mode_refuses_plain_http(tmp_path):
    with pytest.raises(SystemExit):
        qa.main(["live", "--site", str(tmp_path), "--manifest-sha256", "0", "--source-sha", SHA, "--base-url", "http://x/"])


def test_workflow_checks_before_and_after_publishing():
    text = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
    assert "needs: [tests, build, bundle-qa]" in text  # nothing is published before the browser check
    assert "tools/pages_site_qa.py bundle" in text and "tools/pages_site_qa.py live" in text
