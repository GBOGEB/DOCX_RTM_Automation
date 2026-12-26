"""tools/pages_qa.py: parity catches a changed, missing or extra file, and the browser finds real faults."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("pages_qa", ROOT / "tools" / "pages_qa.py")
Q = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(Q)
SHA = "a" * 40


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "_site"
    (root / "docs").mkdir(parents=True)
    (root / "empty").mkdir()
    (root / "index.html").write_text('<h1 id="top">Home</h1><a href="docs/">d</a><a href="#top">t</a>')
    (root / "docs" / "index.html").write_text("<h1>Docs</h1>")
    (root / "docs" / "a b.txt").write_text("text")
    write_manifest(root)
    return root


def write_manifest(root):
    files = {p.relative_to(root).as_posix(): Q.digest(p.read_bytes())
             for p in root.rglob("*") if p.is_file() and p.name != Q.MANIFEST}
    (root / Q.MANIFEST).write_text(json.dumps({"source_git_sha": SHA, "files": files}))


@pytest.fixture
def live(site):
    server, base = Q.serve(site)
    yield base
    server.shutdown()
    server.server_close()


def test_every_file_is_read_back(site, live):
    result = Q.hosted(site, live, SHA, attempts=1)
    assert (result["files"], result["failure_count"]) == (4, 0)


def test_one_changed_and_one_missing_live_file_fail(site, live, monkeypatch):
    real = Q.fetch

    def fetch(url):
        if url.endswith("docs/index.html"):
            return 200, b"old page"
        return (404, b"") if url.endswith("a%20b.txt") else real(url)

    monkeypatch.setattr(Q, "fetch", fetch)
    result = Q.hosted(site, live, SHA, attempts=2, wait=0)
    assert result["failures"] == ["docs/a b.txt (HTTP 404)", "docs/index.html (HTTP 200)"]


def test_a_slow_edge_is_retried_then_fully_read_again(site, live, monkeypatch):
    real, seen = Q.fetch, []

    def fetch(url):
        seen.append(url)
        return (404, b"") if len(seen) <= 4 else real(url)

    monkeypatch.setattr(Q, "fetch", fetch)
    result = Q.hosted(site, live, SHA, attempts=3, wait=0)
    assert (result["failure_count"], result["attempts"], len(seen)) == (0, 2, 12)


def test_unlisted_changed_or_wrong_commit_build_is_refused(site):
    with pytest.raises(ValueError, match="not from this commit"):
        Q.load_manifest(site, "b" * 40)
    (site / "extra.txt").write_text("x")
    with pytest.raises(ValueError, match="differ"):
        Q.load_manifest(site, SHA)
    (site / "extra.txt").unlink()
    (site / "index.html").write_text("changed")
    with pytest.raises(ValueError, match="changed after"):
        Q.load_manifest(site, SHA)


def test_local_server_answers_like_github_pages(site):
    assert Q.resolve(site, Q.PREFIX) == (site / "index.html").resolve()
    assert Q.resolve(site, Q.PREFIX + "docs/") == (site / "docs" / "index.html").resolve()
    assert Q.resolve(site, Q.PREFIX + "docs/a%20b.txt") is not None
    assert Q.resolve(site, Q.PREFIX + "empty/") is None
    assert Q.resolve(site, Q.PREFIX + "../secret") is None
    assert Q.resolve(site, "/elsewhere/") is None


def test_only_links_inside_the_site_are_followed():
    base = "https://h.example/site/"
    links = Q.internal_links(base, base, ["a.html", "/site/a.html", "https://other.example/", "/outside", "mailto:x@y.z"])
    assert links == [base + "a.html"]


def test_browser_passes_a_clean_site_and_names_each_fault(site):
    pytest.importorskip("playwright")
    clean = Q.browser(site, None)
    assert (clean["failure_count"], clean["page_views"]) == (0, 6)
    (site / "docs" / "index.html").write_text(
        '<div style="width:3000px">wide</div><script>throw new Error("boom")</script><img src="gone.png">')
    (site / "index.html").write_text('<h1>Home</h1><a href="docs/">d</a><a href="empty/">e</a><a href="#nope">n</a><a href="docs/#lost">l</a>')
    text = "\n".join(Q.browser(site, None)["failures"])
    for expected in ("broken link empty/", "anchor #nope", "anchor docs/#lost", "boom", "gone.png", "no heading", "scrolls sideways"):
        assert expected in text, expected
