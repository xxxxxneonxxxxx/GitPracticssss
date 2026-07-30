#!/usr/bin/env python3
"""Discover and persist conservative product-search URL templates for store websites."""

from __future__ import annotations

import concurrent.futures
import argparse
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DB = Path(__file__).resolve().parent / "data" / "stores.db"
MARKER = "codex-search-marker-9f31"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; StoreSearchDiscovery/1.0)"}


def base_url(raw: str) -> str:
    value = (raw or "").split(";", 1)[0].strip()
    if not value:
        return ""
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    parsed = urllib.parse.urlsplit(value)
    try:
        host = parsed.hostname.encode("idna").decode("ascii") if parsed.hostname else ""
    except UnicodeError:
        return ""
    netloc = host + ((":" + str(parsed.port)) if parsed.port else "")
    return urllib.parse.urlunsplit((parsed.scheme, netloc, "/", "", ""))


def fetch(url: str) -> tuple[int, str, str]:
    request = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            return response.status, response.read(500_000).decode("utf-8", "replace"), response.geturl()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, UnicodeError):
        return 0, "", url


def same_host(a: str, b: str) -> bool:
    return urllib.parse.urlsplit(a).netloc.lower().removeprefix("www.") == urllib.parse.urlsplit(b).netloc.lower().removeprefix("www.")


def form_candidates(home: str, html: str) -> list[str]:
    found: list[str] = []
    for form in re.findall(r"<form\b([^>]*)>(.*?)</form\s*>", html, re.I | re.S):
        attrs, body = form
        action_match = re.search(r"\baction\s*=\s*['\"]([^'\"]+)", attrs, re.I)
        action = urllib.parse.urljoin(home, action_match.group(1) if action_match else "/")
        if not same_host(home, action):
            continue
        names = re.findall(r"<input\b[^>]*\bname\s*=\s*['\"]([^'\"]+)", body, re.I)
        for name in names:
            if re.search(r"q|query|search|text|keyword|term", name, re.I):
                found.append(action + ("&" if "?" in action else "?") + urllib.parse.quote(name, safe="") + "={query}")
    return found


def candidates(home: str, html: str) -> list[str]:
    parsed = urllib.parse.urlsplit(home)
    root = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
    result = form_candidates(home, html)
    known_routes = {
        "5ka.ru": ("/search/?q",),
        "auchan.ru": ("/search/?text", "/search?q"),
        "detmir.ru": ("/search/?text", "/search?q"),
        "dns-shop.ru": ("/search/?q",),
        "domlenta.ru": ("/search/?q", "/search/?query"),
        "lemanapro.ru": ("/search/?text", "/search?q"),
        "lenta.com": ("/search/?search", "/search?q"),
        "tezenis.com": ("/search?q",),
        "vkusvill.ru": ("/search/?q", "/search?q"),
        "winelab.ru": ("/search?q", "/search?query"),
        "ярче.рф": ("/search?q", "/search/?q"),
    }
    host = urllib.parse.urlsplit(home).hostname or ""
    for domain, routes in known_routes.items():
        if host == domain or host.endswith("." + domain):
            result.extend(root + route + "={query}" for route in routes)
    for path, key in (
        ("/search", "q"), ("/search/", "q"), ("/search", "query"),
        ("/search/", "text"), ("/catalogsearch/result/", "q"),
        ("/catalogsearch/result", "q"), ("/search", "text"),
    ):
        result.append(root + path + "?" + key + "={query}")
    # Preserve order while removing duplicates.
    return list(dict.fromkeys(result))


def verify(template: str, home: str) -> bool:
    url = template.replace("{query}", urllib.parse.quote(MARKER, safe=""))
    status, html, final_url = fetch(url)
    if status < 200 or status >= 400 or not same_host(home, final_url):
        return False
    text = (html or "").lower()
    # A search result commonly reflects the query or exposes a search form at this route.
    return MARKER.lower() in text or "search" in urllib.parse.urlsplit(final_url).path.lower()


def discover(home: str) -> tuple[str, str]:
    status, html, final = fetch(home)
    if not status or not same_host(home, final):
        return home, ""
    # A registry pass must have a bounded cost even for stores that silently
    # drop requests.  Forms are first, followed by the most common routes.
    for template in candidates(final, html)[:4]:
        if verify(template, final):
            return home, template
    return home, ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store-ids", nargs="+", type=int,
                        help="limit discovery to these store IDs")
    parser.add_argument("--quiet", action="store_true", help="print only the final summary")
    args = parser.parse_args()
    with sqlite3.connect(DB) as db:
        query = "SELECT DISTINCT website FROM stores WHERE website IS NOT NULL AND trim(website) <> ''"
        params: list[int] = []
        if args.store_ids:
            query += " AND id IN (" + ",".join("?" for _ in args.store_ids) + ")"
            params = args.store_ids
        websites = [row[0] for row in db.execute(query, params)]
    homes = list(dict.fromkeys(base_url(value) for value in websites if base_url(value)))
    results: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        for home, template in pool.map(discover, homes):
            results[home] = template
            if not args.quiet:
                print(f"{home}\t{template or 'NOT_FOUND'}", flush=True)
    with sqlite3.connect(DB) as db:
        for website in websites:
            home = base_url(website)
            template = results.get(home) or None
            if template:
                db.execute("UPDATE stores SET product_search_url=? WHERE website=?", (template, website))
        db.commit()
    print(f"Updated stores: {sum(1 for website in websites if results.get(base_url(website)))} / {len(websites)}")


if __name__ == "__main__":
    main()
