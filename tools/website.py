#!/usr/bin/env python3
"""Build, check and preview the project website (website/, Hugo).

    nix develop .#website -c tools/website.py build   # website/public
    nix develop .#website -c tools/website.py check   # build, then check it
    nix develop .#website -c tools/website.py serve   # build, then serve it

The site is published under a path prefix (https://dmopp.github.io/umbrielmod/),
so `check` resolves every link as the browser would there: a link without the
prefix, to a file that is not built or to an anchor that does not exist fails.
It also enforces what the Content-Security-Policy and accessibility need (no
inline styles or scripts, nothing loaded from elsewhere, alt texts, one h1, a
language) and runs the W3C HTML checker (vnu) when it is installed.
`serve` shows the built site under the same prefix: http://127.0.0.1:8000/umbrielmod/.
.github/workflows/pages.yml runs `check` on every pull request.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import os
import shutil
import subprocess
import sys
import tomllib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "website"
PUBLIC = SITE / "public"

# Attributes that hold a URL the page links to or loads.
URL_ATTRS = {("a", "href"), ("link", "href"), ("img", "src"), ("script", "src"), ("video", "src"),
             ("source", "src"), ("video", "poster"), ("iframe", "src"), ("form", "action")}
# Elements that load something; they must come from the site itself.
LOADED = {("img", "src"), ("script", "src"), ("video", "src"), ("source", "src"), ("video", "poster")}
LOADING_RELS = {"stylesheet", "icon", "preload", "modulepreload", "manifest", "prefetch"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


def base_path() -> str:
    """The path prefix of baseURL in website/hugo.toml, e.g. "/umbrielmod/"."""
    with open(SITE / "hugo.toml", "rb") as f:
        path = urlsplit(tomllib.load(f)["baseURL"]).path
    return path if path.endswith("/") else path + "/"


def build() -> None:
    hugo = shutil.which("hugo")
    if hugo is None:
        sys.exit("hugo not found – run this in the dev shell: nix develop .#website -c tools/website.py …")
    proc = subprocess.run([hugo, "--source", str(SITE), "--cleanDestinationDir", "--printPathWarnings",
                           "--logLevel", "warn"], capture_output=True, text=True)
    output = proc.stdout + proc.stderr
    problems = [line for line in output.splitlines() if line.startswith(("WARN", "ERROR"))]
    if proc.returncode != 0 or problems:
        sys.stderr.write(output)
        sys.exit("hugo: the build failed or reported warnings")
    print(f"built {PUBLIC.relative_to(ROOT)}/ with {subprocess.run([hugo, 'version'], capture_output=True, text=True).stdout.split()[1]}")


class Page(HTMLParser):
    """What the checks need from one HTML file."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: list[str] = []
        self.urls: list[tuple[str, str, str, bool]] = []  # (tag, attribute, value, loaded by the page)
        self.errors: list[str] = []
        self.stack: list[tuple[str, int]] = []
        self.h1 = 0
        self.lang = ""
        self.csp = ""
        self.title = False
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        a = dict(attrs)
        if tag not in VOID:
            self.stack.append((tag, line))
        if tag == "html":
            self.lang = a.get("lang") or ""
        if tag == "h1":
            self.h1 += 1
        if tag == "title":
            self.title = True
        if tag == "meta" and (a.get("http-equiv") or "").lower() == "content-security-policy":
            self.csp = a.get("content") or ""
        if tag == "style":
            self.errors.append(f"line {line}: <style> element (the CSP allows only style sheets of the site)")
        if tag == "script":
            if not a.get("src"):
                self.errors.append(f"line {line}: inline <script> (the CSP allows only scripts of the site)")
            self.in_script = True
        if tag == "pre" and "tabindex" not in a:
            self.errors.append(f"line {line}: <pre> without tabindex (a block that scrolls sideways needs the keyboard)")
        if tag == "img" and "alt" not in a:
            self.errors.append(f"line {line}: <img src={a.get('src')!r}> without alt attribute")
        for name, value in attrs:
            if name == "id":
                self.ids.append(value or "")
            if name == "style":
                self.errors.append(f"line {line}: style attribute on <{tag}> (blocked by the CSP)")
            if name.startswith("on"):
                self.errors.append(f"line {line}: event handler {name} on <{tag}> (blocked by the CSP)")
            loaded = (tag, name) in LOADED or (
                tag == "link" and bool(LOADING_RELS & set((a.get("rel") or "").lower().split())))
            if (tag, name) in URL_ATTRS and value is not None:
                self.urls.append((tag, name, value, loaded))
            if name == "srcset":
                for part in (value or "").split(","):
                    if part.strip():
                        self.urls.append((tag, "src", part.split()[0], True))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        line = self.getpos()[0]
        if tag == "script":
            self.in_script = False
        if tag in VOID:
            return
        if not self.stack or self.stack[-1][0] != tag:
            open_ = f"<{self.stack[-1][0]}> from line {self.stack[-1][1]}" if self.stack else "nothing"
            self.errors.append(f"line {line}: </{tag}> closes {open_}")
            if any(t == tag for t, _ in self.stack):  # resynchronise
                while self.stack and self.stack[-1][0] != tag:
                    self.stack.pop()
                self.stack.pop()
            return
        self.stack.pop()

    def handle_data(self, data):
        if self.in_script and data.strip():
            self.errors.append(f"line {self.getpos()[0]}: inline script code")


def target_file(path: str) -> Path | None:
    """The built file a site path (without the prefix) is served from, as GitHub Pages does."""
    rel = unquote(path)
    candidate = PUBLIC / rel
    if rel == "" or rel.endswith("/"):
        candidate = candidate / "index.html"
    elif candidate.is_dir():
        candidate = candidate / "index.html"
    try:
        candidate.resolve().relative_to(PUBLIC.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def check() -> int:
    prefix = base_path()
    pages: dict[Path, Page] = {}
    for html in sorted(PUBLIC.rglob("*.html")):
        page = Page()
        page.feed(html.read_text(encoding="utf-8"))
        page.close()
        pages[html] = page

    problems: list[str] = []
    for html, page in pages.items():
        name = html.relative_to(PUBLIC)
        say = functools.partial(lambda n, msg: problems.append(f"{n}: {msg}"), name)
        for err in page.errors:
            say(err)
        for tag, _line in page.stack:
            say(f"<{tag}> is never closed")
        if not page.lang:
            say("<html> has no lang attribute")
        if not page.title:
            say("no <title>")
        if page.h1 != 1:
            say(f"{page.h1} <h1> elements instead of one")
        if "default-src 'none'" not in page.csp:
            say("no Content-Security-Policy with default-src 'none'")
        for dup in sorted({i for i in page.ids if page.ids.count(i) > 1}):
            say(f"id {dup!r} is used more than once")

        for tag, attr, url, loaded in page.urls:
            parts = urlsplit(url)
            if parts.scheme in ("http", "https", "mailto"):
                if parts.scheme == "http":
                    say(f"insecure link {url}")
                if loaded:
                    say(f"<{tag} {attr}={url!r}> loads something from another site")
                continue
            if parts.scheme or parts.netloc:
                say(f"unexpected URL {url!r}")
                continue
            if not parts.path:  # "#anchor" on the same page
                if parts.fragment and parts.fragment not in page.ids:
                    say(f"link to #{parts.fragment}, which this page does not have")
                continue
            if not parts.path.startswith(prefix):
                say(f"link {url!r} does not start with {prefix} – it breaks on GitHub Pages")
                continue
            target = target_file(parts.path[len(prefix):])
            if target is None:
                say(f"link {url!r} points to a file that is not built")
                continue
            if parts.fragment and target.suffix == ".html":
                if parts.fragment not in pages[target].ids:
                    say(f"link {url!r}: {target.relative_to(PUBLIC)} has no #{parts.fragment}")

    links = sum(len(p.urls) for p in pages.values())
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print(f"website check: {len(problems)} problem(s) in {len(pages)} pages", file=sys.stderr)
        return 1
    print(f"website check: {len(pages)} pages, {links} links and resources – all fine under {prefix}")
    return 0


def vnu() -> int:
    exe = shutil.which("vnu")
    if exe is None:
        print("vnu (W3C HTML checker) not found – skipped; the dev shell .#website has it")
        return 0
    proc = subprocess.run([exe, "--errors-only", "--also-check-css", "--skip-non-html", "--format", "gnu",
                           str(PUBLIC)])
    if proc.returncode == 0:
        print("vnu: no HTML or CSS errors")
    return proc.returncode


def serve(port: int) -> None:
    prefix = base_path()

    class Handler(http.server.SimpleHTTPRequestHandler):
        def translate_path(self, path):
            path = urlsplit(path).path
            if not path.startswith(prefix):
                return str(PUBLIC / "does-not-exist")
            return super().translate_path("/" + path[len(prefix):])

        def send_error(self, code, message=None, explain=None):
            if code == 404 and (PUBLIC / "404.html").is_file():  # as GitHub Pages does
                body = (PUBLIC / "404.html").read_bytes()
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
                return
            super().send_error(code, message, explain)

    handler = functools.partial(Handler, directory=str(PUBLIC))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"serving {PUBLIC.relative_to(ROOT)}/ at http://127.0.0.1:{port}{prefix} (Ctrl+C ends it)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build", help="build website/public with Hugo")
    sub.add_parser("check", help="build, then check links, CSP rules and HTML")
    p_serve = sub.add_parser("serve", help="build, then serve the site under its path prefix")
    p_serve.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = parser.parse_args()

    build()
    if args.command == "check":
        return check() or vnu()
    if args.command == "serve":
        serve(args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
