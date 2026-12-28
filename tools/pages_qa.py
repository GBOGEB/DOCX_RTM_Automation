"""Check the published site: every file on the live host, and the entry pages in a real browser.

    python tools/pages_qa.py hosted  --site _site --base https://.../ --sha <40-hex> --out receipt.json
    python tools/pages_qa.py browser --site _site [--base https://.../] --out receipt.json

``hosted`` downloads every file named in ``jade-manifest.json`` twice and compares SHA-256. The shared
deploy job reads back only the first 60 files.

``browser`` opens the entry page and every page it links to at three viewports. It fails on a page
error, a console error, a failed same-origin request, a broken internal link or anchor, a missing
heading, or sideways scrolling. Without ``--base`` it serves the built files the way GitHub Pages does.
Third-party images (badges) are replaced by a blank image, and external links are not checked.

Neither command deploys or approves anything.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MANIFEST = "jade-manifest.json"
PREFIX = "/DOCX_RTM_Automation/"
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
VIEWPORTS = ((1440, 1000), (1280, 800), (390, 844))
BLANK = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def load_manifest(site: Path, sha: str) -> dict[str, str]:
    """File -> SHA-256 for everything that must be live, after checking the built copy itself."""
    if not SHA40.match(sha):
        raise ValueError("--sha must be a full commit SHA")
    body = (site / MANIFEST).read_bytes()
    manifest = json.loads(body)
    if manifest.get("source_git_sha") != sha:
        raise ValueError("the built site is not from this commit")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files or "index.html" not in files:
        raise ValueError("the manifest lists no entry page")
    built = {p.relative_to(site).as_posix() for p in site.rglob("*") if p.is_file()} - {MANIFEST}
    if built != set(files):
        raise ValueError(f"manifest and build differ: {sorted(built ^ set(files))[:5]}")
    for rel, expected in files.items():
        if digest((site / rel).read_bytes()) != expected:
            raise ValueError(f"built file changed after the manifest: {rel}")
    return {**files, MANIFEST: digest(body)}


def fetch(url: str) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (urllib.error.URLError, OSError):
        return 0, b""


def mismatches(base: str, expected: dict[str, str], workers: int = 12) -> list[str]:
    def check(item: tuple[str, str]) -> str | None:
        rel, want = item
        status, body = fetch(base + urllib.parse.quote(rel))
        return None if status == 200 and digest(body) == want else f"{rel} (HTTP {status})"

    with ThreadPoolExecutor(workers) as pool:
        return sorted(bad for bad in pool.map(check, expected.items()) if bad)


def hosted(site: Path, base: str, sha: str, attempts: int = 8, wait: float = 10) -> dict:
    expected = load_manifest(site, sha)
    todo, tries = expected, 0
    while True:  # a fresh deploy can take a moment to reach every edge server
        tries += 1
        bad = mismatches(base, todo)
        if not bad or tries >= attempts:
            break
        names = {line.rsplit(" (HTTP", 1)[0] for line in bad}
        todo = {rel: want for rel, want in expected.items() if rel in names}
        time.sleep(wait)
    if not bad:
        bad = mismatches(base, expected)  # second full read
    return {"check": "hosted", "base": base, "source_git_sha": sha, "files": len(expected),
            "attempts": tries, "failures": bad[:50], "failure_count": len(bad)}


def resolve(site: Path, path: str) -> Path | None:
    """The file GitHub Pages serves for a URL path, or None for its 404."""
    if not path.startswith(PREFIX):
        return None
    root = site.resolve()
    target = (root / urllib.parse.unquote(path[len(PREFIX):])).resolve()
    if target != root and root not in target.parents:
        return None
    if path.endswith("/"):
        target = target / "index.html"
    for candidate in (target, target.with_name(target.name + ".html")):
        if candidate.is_file():
            return candidate
    if target.is_dir() and (target / "index.html").is_file():
        return target / "index.html"
    return None


def serve(site: Path) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            found = resolve(site, urllib.parse.urlsplit(self.path).path)
            body = found.read_bytes() if found else b"not found"
            kind = (mimetypes.guess_type(found.name)[0] if found else None) or "text/plain"
            self.send_response(200 if found else 404)
            self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith("text/") else ""))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}{PREFIX}"


def internal_links(base: str, page: str, hrefs: list[str]) -> list[str]:
    """Absolute links that stay inside the site, without duplicates."""
    out = {}
    for href in hrefs:
        url = urllib.parse.urljoin(page, href)
        if url.startswith(base):
            out[url] = None
    return list(out)


def browser(site: Path, base: str | None) -> dict:
    from playwright.sync_api import sync_playwright  # only this command needs it

    server = None
    if base is None:
        server, base = serve(site)
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(base))
    failures: list[str] = []
    visited = 0
    try:
        with sync_playwright() as p:
            chromium = p.chromium.launch()
            links: list[str] = []
            anchors: dict[str, list[str]] = {}  # page URL -> fragments the entry page points at
            first = chromium.new_page()
            first.route(lambda url: not url.startswith(origin), lambda route: route.abort())
            first.goto(base, wait_until="domcontentloaded")
            hrefs = first.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))")
            for url in internal_links(base, base, hrefs):
                plain, fragment = urllib.parse.urldefrag(url)
                if fragment:
                    anchors.setdefault(plain, []).append(urllib.parse.unquote(fragment))
                if plain not in links and plain != base:
                    links.append(plain)
            first.close()
            pages = [base]
            for url in links:
                status, _ = fetch(url)
                if status != 200:
                    failures.append(f"entry page: broken link {url[len(base):]} (HTTP {status})")
                elif urllib.parse.urlsplit(url).path.endswith((".html", "/")):
                    pages.append(url)
            for width, height in VIEWPORTS:
                context = chromium.new_context(viewport={"width": width, "height": height})
                context.route(
                    lambda url: not url.startswith(origin),
                    lambda route: route.fulfill(body=BLANK, content_type="image/gif")
                    if route.request.resource_type == "image" else route.continue_(),
                )
                for url in pages:
                    where = f"{url[len(base):] or 'entry page'} at {width}x{height}"
                    page = context.new_page()
                    page.on("pageerror", lambda e, w=where: failures.append(f"{w}: page error {e}"))
                    page.on("console", lambda m, w=where: failures.append(f"{w}: console {m.text}")
                            if m.type == "error" else None)
                    page.on("response", lambda r, w=where: failures.append(f"{w}: HTTP {r.status} {r.url}")
                            if r.status >= 400 and r.url.startswith(origin) else None)
                    page.goto(url, wait_until="load")
                    visited += 1
                    if (width, height) == VIEWPORTS[0]:
                        for name in anchors.get(url, []):
                            if not page.evaluate("id => !!document.getElementById(id)", name):
                                failures.append(f"entry page: anchor {url[len(base):]}#{name} does not exist")
                    if not page.evaluate("!!document.querySelector('h1')?.innerText.trim()"):
                        failures.append(f"{where}: no heading")
                    extra = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                    if extra > 1:
                        failures.append(f"{where}: scrolls sideways by {extra}px")
                    page.close()
                context.close()
            chromium.close()
    finally:
        if server:
            server.shutdown()
            server.server_close()
    if visited < len(VIEWPORTS):
        failures.append("fewer page views than viewports")
    return {"check": "browser", "base": base, "pages": len(pages), "page_views": visited,
            "internal_links": len(links), "anchors": sum(map(len, anchors.values())),
            "viewports": [f"{w}x{h}" for w, h in VIEWPORTS],
            "failures": failures[:50], "failure_count": len(failures)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("hosted", "browser"))
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--base")
    parser.add_argument("--sha", default="")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    base = args.base.rstrip("/") + "/" if args.base else None
    if base and not base.startswith("https://"):
        parser.error("--base must be an https URL")
    if args.command == "hosted":
        if not base:
            parser.error("hosted needs --base")
        result = hosted(args.site, base, args.sha)
    else:
        result = browser(args.site, base)
    result["verdict"] = "FAIL" if result["failure_count"] else "PASS"
    args.out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(result, indent=1, sort_keys=True))
    return 1 if result["failure_count"] else 0


if __name__ == "__main__":
    sys.exit(main())
