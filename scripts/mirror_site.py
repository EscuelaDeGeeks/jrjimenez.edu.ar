#!/usr/bin/env python3
"""Mirror juanramonjimenez-pulgarin.com into this repository as a static site.

Run from anywhere: ``python scripts/mirror_site.py``. It removes the previously
mirrored files, then downloads every page (sitemap + crawl) and every asset they
use (CSS, JS, images, fonts, Elementor lazy-loaded webpack chunks), and rewrites:

- links and assets of the site to root-relative paths (``/contacto/``, ``/wp-content/...``),
  served by GitHub Pages under jrjimenez.edu.ar;
- canonical/Open Graph/feed URLs and remaining mentions of the domain to jrjimenez.edu.ar;
- the school email to info@jrjimenez.edu.ar.

WordPress backend endpoints (``/wp-admin/admin-ajax.php``, ``/wp-json/``, ``*.php``)
cannot exist on a static host, so they keep pointing at the live WordPress site:
the contact forms still submit there.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "juanramonjimenez-pulgarin.com"
LIVE_ORIGIN = f"https://{DOMAIN}"
NEW_DOMAIN = "jrjimenez.edu.ar"
NEW_ORIGIN = f"https://{NEW_DOMAIN}"
EMAILS = {"i.juanramonjimenez@gmail.com": "info@jrjimenez.edu.ar"}
# Stands for LIVE_ORIGIN in backend URLs while the remaining mentions of the domain are replaced.
BACKEND_MARK = "\x00wordpress-backend\x00"
USER_AGENT ="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

# Kept when the previous mirror is removed.
KEEP = {".git", ".gitignore", ".nojekyll", "CNAME", "AGENTS.md", "scripts", "terminals", ".alta", ".claude"}

ASSET_EXTENSIONS = {
    ".css", ".js", ".mjs", ".json", ".map", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif",
    ".svg", ".ico", ".woff", ".woff2", ".ttf", ".eot", ".otf", ".mp4", ".webm", ".mp3", ".pdf",
}
TEXT_EXTENSIONS = {".html", ".css", ".js", ".mjs", ".json", ".svg"}

# A URL of the site, plain (https://dom/a/b) or JSON-escaped (https:\/\/dom\/a\/b).
SITE_URL_RE = re.compile(
    r"(?:https?:)?(?:\\?/){2}(?:www\.)?" + re.escape(DOMAIN) + r"((?:\\?/[^\s\"'<>()\\,&]*)*)"
)
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", re.I)
CSS_IMPORT_RE = re.compile(r"@import\s+(['\"])([^'\"]+)\1", re.I)
ATTR_RE = re.compile(r"""\b(?:href|src|data-src|data-lazy-src|poster|srcset|data-srcset)\s*=\s*(["'])(.*?)\1""", re.I | re.S)
SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.I | re.S)
CHUNK_RE = re.compile(r"[\"']([\w.-]+\.bundle(?:\.min)?\.js)[\"']")
# Elementor's AssetsLoader map: `${assetsUrl}lib/share-link/share-link${min}.js?ver=...`.
ASSETS_LOADER_RE = re.compile(r"`\$\{\w+\}((?:lib|css|js)/[\w./-]*(?:\$\{\w+\}[\w./-]*)?\.(?:js|css))")

# Parts of a page whose URLs must be absolute: canonical/alternate links, social meta, JSON-LD.
ABSOLUTE_CONTEXT_RE = re.compile(
    r"<link\b[^>]*\brel=[\"'](?:canonical|shortlink|alternate)[\"'][^>]*>"
    r"|<meta\b[^>]*\b(?:property|name)=[\"'](?:og:|twitter:)[^>]*>"
    r"|<script\b[^>]*application/ld\+json[^>]*>.*?</script>",
    re.I | re.S,
)
# WordPress head links that only make sense with a live WordPress behind.
DROP_HEAD_RE = re.compile(
    r"[ \t]*<link\b[^>]*\brel=[\"'](?:https://api\.w\.org/|EditURI|wlwmanifest)[\"'][^>]*>\s*\n?"
    r"|[ \t]*<link\b[^>]*\brel=[\"']alternate[\"'][^>]*(?:oembed|wp-json)[^>]*>\s*\n?",
    re.I,
)


def fetch(url: str) -> bytes | None:
    result = subprocess.run(
        ["curl", "-fsSL", "--compressed", "--retry", "4", "--retry-delay", "1", "-A", USER_AGENT, url],
        capture_output=True,
    )
    return result.stdout if result.returncode == 0 else None


def is_backend(path: str) -> bool:
    return path.startswith(("/wp-admin", "/wp-json", "/wp-login", "/xmlrpc")) or path.endswith(".php")


def is_asset(path: str) -> bool:
    return path.startswith(("/wp-content", "/wp-includes")) or Path(path).suffix.lower() in ASSET_EXTENSIONS


def is_file(path: str) -> bool:
    """An asset path that names a file (not a base folder such as Elementor's `urls.assets`)."""
    return bool(Path(path).suffix) and not path.endswith("/")


def is_feed(path: str) -> bool:
    return path.rstrip("/").endswith("/feed")


def page_file(path: str) -> Path:
    """Local file of a page path: /a/b/ -> a/b/index.html."""
    return ROOT / unquote(path).strip("/") / "index.html"


def asset_file(path: str) -> Path:
    return ROOT / unquote(path).lstrip("/")


def site_path(url: str) -> tuple[str, str] | None:
    """(path, query) of a URL of the site, or None for another site."""
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    if parts.scheme not in ("http", "https") or host != DOMAIN:
        return None
    return parts.path or "/", parts.query


def clean_previous_mirror() -> None:
    for entry in ROOT.iterdir():
        if entry.name in KEEP:
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def sitemap_urls() -> list[str]:
    urls: list[str] = []
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    index = fetch(f"{LIVE_ORIGIN}/wp-sitemap.xml")
    if not index:
        raise RuntimeError("cannot fetch the sitemap")
    for loc in ET.fromstring(index).findall("sm:sitemap/sm:loc", ns):
        body = fetch(loc.text.strip())
        if body:
            urls += [u.text.strip() for u in ET.fromstring(body).findall("sm:url/sm:loc", ns)]
    return urls


def urls_in_text(text: str, base: str) -> set[str]:
    """Absolute URLs referenced by a page, stylesheet or script."""
    found = {LIVE_ORIGIN + m.group(1).replace("\\/", "/") for m in SITE_URL_RE.finditer(text)}
    # Attributes only in markup: inside scripts, `src=` is code, not a link.
    markup = "" if base.endswith((".js", ".css")) else SCRIPT_RE.sub("", text)
    for m in ATTR_RE.finditer(markup):
        for candidate in m.group(2).split(","):
            ref = candidate.strip().split(" ")[0]
            if ref and not ref.startswith(("data:", "mailto:", "tel:", "javascript:", "#", "{")):
                found.add(urljoin(base, ref.replace("&amp;", "&")))
    styles = text if base.endswith(".css") else markup
    for regex in (CSS_URL_RE, CSS_IMPORT_RE):
        for m in regex.finditer(styles):
            ref = m.group(2).strip()
            if not ref.startswith(("data:", "#")):
                found.add(urljoin(base, ref))
    if base.endswith(".js"):
        found |= {urljoin(base, name) for name in CHUNK_RE.findall(text)}
        if "/assets/" in base:
            assets_root = base[: base.index("/assets/") + len("/assets/")]
            for name in ASSETS_LOADER_RE.findall(text):
                found.add(urljoin(assets_root, re.sub(r"\$\{\w+\}", ".min", name)))
    return {u.split("#")[0] for u in found}


def rewrite_site_url(match: re.Match[str], absolute: bool) -> str:
    raw = match.group(0)
    escaped = "\\/" in raw
    rest = match.group(1).replace("\\/", "/")
    parts = urlsplit(rest)
    path, query, fragment = parts.path, parts.query, parts.fragment
    if is_backend(path):
        out = BACKEND_MARK + rest
    elif not path and not query:
        out = NEW_ORIGIN
    else:
        if is_asset(path):
            query = ""
        out = (NEW_ORIGIN if absolute else "") + (path or "/")
        out += f"?{query}" if query else ""
        out += f"#{fragment}" if fragment else ""
    return out.replace("/", "\\/") if escaped else out


def rewrite(text: str, absolute: bool = False) -> str:
    """Point URLs of the live site to the mirror and apply the new domain and email."""
    if not absolute:
        text = DROP_HEAD_RE.sub("", text)
        text = ABSOLUTE_CONTEXT_RE.sub(lambda m: rewrite(m.group(0), absolute=True), text)
    text = SITE_URL_RE.sub(lambda m: rewrite_site_url(m, absolute), text)
    text = re.sub(r"(?:www\.)?" + re.escape(DOMAIN), NEW_DOMAIN, text)
    text = text.replace(BACKEND_MARK, LIVE_ORIGIN)
    for old, new in EMAILS.items():
        text = text.replace(old, new).replace(old.replace("@", "%40"), new.replace("@", "%40"))
    return text


def main() -> int:
    clean_previous_mirror()

    pages: dict[str, bytes] = {}
    queue = [u for u in sitemap_urls() + [LIVE_ORIGIN + "/"]]
    seen_pages: set[str] = set()
    asset_urls: set[str] = set()
    while queue:
        url = queue.pop(0)
        sp = site_path(url)
        if not sp or sp[1] or is_backend(sp[0]) or is_asset(sp[0]):
            continue
        path = sp[0] if sp[0].endswith("/") else sp[0] + "/"
        if path in seen_pages:
            continue
        seen_pages.add(path)
        body = fetch(LIVE_ORIGIN + path)
        if body is None:
            print(f"FAIL page {path}", file=sys.stderr)
            continue
        print(f"page {path}")
        pages[path] = body
        if is_feed(path):
            continue
        for ref in urls_in_text(body.decode("utf-8", "replace"), LIVE_ORIGIN + path):
            rsp = site_path(ref)
            if not rsp or is_backend(rsp[0]):
                continue
            if is_asset(rsp[0]):
                if is_file(rsp[0]):
                    asset_urls.add(LIVE_ORIGIN + rsp[0])
            else:
                queue.append(ref)

    assets: dict[str, bytes] = {}
    pending = set(asset_urls)
    with ThreadPoolExecutor(max_workers=8) as pool:
        while pending:
            batch = sorted(pending - assets.keys())
            pending = set()
            for url, body in zip(batch, pool.map(fetch, batch)):
                if body is None:
                    print(f"FAIL asset {url}", file=sys.stderr)
                    assets[url] = b""
                    continue
                assets[url] = body
                if Path(urlsplit(url).path).suffix.lower() in (".css", ".js"):
                    for ref in urls_in_text(body.decode("utf-8", "replace"), url):
                        rsp = site_path(ref)
                        if rsp and is_asset(rsp[0]) and is_file(rsp[0]) and not is_backend(rsp[0]):
                            candidate = LIVE_ORIGIN + rsp[0]
                            if candidate not in assets:
                                pending.add(candidate)
            print(f"assets: {len(assets)} fetched, {len(pending)} more found")

    for url, body in assets.items():
        if not body:
            continue
        dest = asset_file(urlsplit(url).path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.suffix.lower() in TEXT_EXTENSIONS:
            body = rewrite(body.decode("utf-8", "replace")).encode("utf-8")
        dest.write_bytes(body)

    for path, body in pages.items():
        dest = page_file(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(rewrite(body.decode("utf-8", "replace"), absolute=is_feed(path)), encoding="utf-8")

    failed = sum(1 for b in assets.values() if not b)
    print(f"Done: {len(pages)} pages, {len(assets) - failed} assets, {failed} failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
