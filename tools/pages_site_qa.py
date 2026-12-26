#!/usr/bin/env python3
"""Check the published site against the bundle that was hashed for it, and open it in a browser (JADE H11).

  bundle  before publishing: the downloaded bundle equals jade-manifest.json, no file is extra,
          and its pages open cleanly from loopback under the real base path.
  live    after publishing: EVERY file in the manifest is fetched from the live site and compared
          (the shared deploy workflow compares the first 60), then the live pages are opened.

Pages opened: the entry page and every page of this site that it links to, at three screen sizes.
A page fails on an HTTP error, a script error, a console error or failed request of the site's own
files, or when it is wider than the screen. Other hosts (badges) are listed, never judged; in bundle
mode they are not contacted at all.

A link from the entry page must resolve on the site. The one exception is a link to a repository
folder: GitHub shows folders, Pages does not. Those are counted in the receipt.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "jade-manifest.json"
SCHEMA = "docx-rtm.pages-site-qa/1.0"
BASE_PATH = "/DOCX_RTM_Automation/"
# The GitHub Pages theme loads anchor-js from a CDN and calls `anchors.add()` inline (links on
# headings, cosmetic). This stand-in is defined first and the real script replaces it when it loads,
# so a CDN outage is not judged as an error of this site.
THEME_STAND_IN = "window.anchors = {add: function () {}};"
VIEWPORTS = {"desktop": (1366, 900), "tablet": (768, 1024), "mobile": (390, 844)}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest(site: Path, digest: str, source_sha: str) -> dict[str, str]:
    """The file list of the hashed bundle. Refuses another digest, another commit and an empty list."""
    body = (site / MANIFEST).read_bytes()
    if sha256(body) != digest:
        raise ValueError(f"{MANIFEST} digest differs from the build output")
    manifest = json.loads(body)
    if manifest.get("source_git_sha") != source_sha:
        raise ValueError("bundle was built from another commit")
    if not manifest.get("files"):
        raise ValueError("bundle lists no files")
    return dict(manifest["files"])


def bundle_errors(site: Path, files: dict[str, str]) -> list[str]:
    present = {p.relative_to(site).as_posix() for p in site.rglob("*") if p.is_file() or p.is_symlink()} - {MANIFEST}
    errors = [f"not in the manifest: {name}" for name in sorted(present - set(files))]
    for name, digest in sorted(files.items()):
        path = site / name
        if name not in present or path.is_symlink():
            errors.append(f"missing or a link: {name}")
        elif sha256(path.read_bytes()) != digest:
            errors.append(f"changed after the build: {name}")
    return errors


def fetch(url: str) -> bytes | None:
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "docx-rtm-pages-qa/1"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read() if response.status == 200 else None
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def live_errors(base: str, files: dict[str, str], digest: str, attempts: int = 6, wait_s: float = 10.0) -> list[str]:
    """Compare every published file with the manifest; only the files still wrong are tried again."""
    todo = {**files, MANIFEST: digest}

    def differs(item: tuple[str, str]) -> bool:
        # The digest in the query keeps a copy cached before this deployment from answering.
        body = fetch(base + urllib.parse.quote(item[0]) + "?qa=" + digest[:12])
        return body is None or sha256(body) != item[1]

    for attempt in range(attempts):
        if attempt:
            time.sleep(wait_s)
        with ThreadPoolExecutor(max_workers=8) as pool:
            items = sorted(todo.items())
            todo = {name: want for (name, want), bad in zip(items, pool.map(differs, items)) if bad}
        if not todo:
            return []
    return [f"live file differs or is missing: {name}" for name in sorted(todo)]


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        self.links += [value for key, value in attrs if tag == "a" and key == "href" and value]


def entry_links(html: str, files: dict[str, str], repo: Path = ROOT) -> tuple[list[str], list[str], list[str]]:
    """(pages of this site linked from the entry page, folder links, links that resolve nowhere)."""
    parser = _Links()
    parser.feed(html)
    pages, folders, broken = set(), set(), set()
    for raw in parser.links:
        split = urllib.parse.urlsplit(raw)
        if split.scheme or split.netloc or not split.path:
            continue
        path = urllib.parse.unquote(urllib.parse.urljoin(BASE_PATH, split.path))
        if not path.startswith(BASE_PATH):
            broken.add(raw)
            continue
        rel = path[len(BASE_PATH):]
        candidates = [rel + "index.html"] if rel == "" or rel.endswith("/") else [rel, rel + ".html", rel + "/index.html"]
        hit = next((name for name in candidates if name in files), None)
        if hit:
            if hit.endswith(".html"):
                pages.add(hit)
        elif (repo / rel).is_dir():
            folders.add(rel)
        else:
            broken.add(rel)
    return sorted(pages), sorted(folders), sorted(broken)


def browser_check(base: str, pages: list[str], out_dir: Path, offline: bool) -> tuple[list[dict], list[str], list[str]]:
    from playwright.sync_api import sync_playwright

    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(base))
    rows, errors, hosts = [], [], set()

    def own(url: str) -> bool:
        return url.startswith(origin + "/") and not urllib.parse.urlsplit(url).path.endswith("/favicon.ico")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for size, (width, height) in VIEWPORTS.items():
            context = browser.new_context(viewport={"width": width, "height": height})
            if offline:
                context.route(lambda url: not url.startswith(origin + "/"), lambda route: route.abort())
            context.add_init_script(THEME_STAND_IN)
            for name in pages:
                page, problems = context.new_page(), []
                page.on("pageerror", lambda exc, p=problems: p.append(f"script error: {exc}"))
                page.on("console", lambda m, p=problems: p.append(f"console: {m.text}")
                        if m.type == "error" and own((m.location or {}).get("url", "")) else None)
                page.on("requestfailed", lambda r, p=problems: p.append(f"request failed: {r.url}") if own(r.url) else None)
                page.on("request", lambda r: hosts.add(urllib.parse.urlsplit(r.url).netloc))
                response = page.goto(base + ("" if name == "index.html" else urllib.parse.quote(name)), wait_until="load", timeout=60_000)
                if not response or response.status != 200:
                    problems.append(f"HTTP {response.status if response else 0}")
                if not page.evaluate("document.body.innerText.trim().length > 0"):
                    problems.append("page is empty")
                if page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1"):
                    problems.append("page wider than the screen")
                shot = f"{name.replace('/', '__')}--{size}.png"
                page.screenshot(path=str(out_dir / shot))
                rows.append({"page": name, "viewport": size, "status": "FAIL" if problems else "PASS",
                             "problems": problems, "screenshot": shot})
                errors += [f"{size} {name}: {problem}" for problem in problems]
                page.close()
            context.close()
        browser.close()
    return rows, errors, sorted(hosts - {urllib.parse.urlsplit(base).netloc})


class _SiteHandler(SimpleHTTPRequestHandler):
    """Serve the bundle under the base path it has on GitHub Pages."""

    def translate_path(self, path: str) -> str:
        clean = urllib.parse.urlsplit(path).path
        return super().translate_path("/" + clean[len(BASE_PATH):] if clean.startswith(BASE_PATH) else "/__outside_the_site__")

    def log_message(self, *args) -> None:
        pass


def run(mode: str, site: Path, digest: str, source_sha: str, out_dir: Path, base_url: str = "") -> dict:
    site, rows, hosts, folders, checked, server = site.resolve(), [], [], [], 0, None
    try:
        files = load_manifest(site, digest, source_sha)
        errors = bundle_errors(site, files)
    except (OSError, ValueError) as exc:
        files, errors = {}, [str(exc)]
    if not errors:
        checked = len(files) + 1
        if mode == "live":
            base = base_url.rstrip("/") + "/"
            errors = live_errors(base, files, digest)
        else:
            server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_SiteHandler, directory=str(site)))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_port}{BASE_PATH}"
    if not errors:
        pages, folders, broken = entry_links((site / "index.html").read_text(encoding="utf-8"), files)
        errors = [f"entry page links to nothing: {link}" for link in broken]
        rows, page_errors, hosts = browser_check(base, sorted({"index.html", *pages}), out_dir, offline=mode == "bundle")
        errors += page_errors
    if server:
        server.shutdown()
        server.server_close()
    return {"schema": SCHEMA, "mode": mode, "status": "FAIL" if errors else "PASS", "source_sha": source_sha,
            "manifest_sha256": digest, "files_compared": checked, "pages_opened": len(rows),
            "folder_links_that_only_work_on_github": folders, "other_hosts": hosts, "pages": rows,
            "errors": errors[:200], "error_count": len(errors), "merge_authorized": False, "release_authorized": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=("bundle", "live"))
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--base-url", default="")
    parser.add_argument("--out", type=Path, default=Path("pages-qa"))
    args = parser.parse_args(argv)
    if args.mode == "live" and not args.base_url.startswith("https://"):
        parser.error("live mode needs an https --base-url")
    args.out.mkdir(parents=True, exist_ok=True)
    result = run(args.mode, args.site, args.manifest_sha256, args.source_sha, args.out, args.base_url)
    (args.out / "pages-site-qa.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    keys = ("mode", "status", "files_compared", "pages_opened", "error_count", "folder_links_that_only_work_on_github", "other_hosts")
    print(json.dumps({key: result[key] for key in keys}, sort_keys=True))
    for error in result["errors"][:40]:
        print("::error title=PAGES_SITE_QA::" + error.replace("%", "%25").replace("\n", " "))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
