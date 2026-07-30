#!/usr/bin/env python3
"""Check configured product search endpoints and persist search_support."""

from __future__ import annotations

import concurrent.futures
import argparse
import sqlite3
import urllib.parse
from pathlib import Path

from discover_search_urls import fetch

DB = Path(__file__).resolve().parent / "data" / "stores.db"
MARKER = "codex-search-check-7c14"


def check(template: str) -> tuple[str, str, int]:
    url = template.replace("{query}", urllib.parse.quote(MARKER, safe=""))
    status, html, final_url = fetch(url)
    if 200 <= status < 400:
        return template, "accessible", status
    if status in (401, 403, 429):
        return template, "blocked", status
    if status >= 500:
        return template, "server_error", status
    return template, "unreachable", status


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store-ids", nargs="+", type=int,
                        help="limit checks and updates to these store IDs")
    parser.add_argument("--quiet", action="store_true", help="print only the final summary")
    args = parser.parse_args()
    with sqlite3.connect(DB) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(stores)")}
        if "search_support" not in columns:
            db.execute("ALTER TABLE stores ADD COLUMN search_support TEXT")
        query = "SELECT DISTINCT product_search_url FROM stores WHERE product_search_url IS NOT NULL AND trim(product_search_url) <> ''"
        params: list[int] = []
        if args.store_ids:
            query += " AND id IN (" + ",".join("?" for _ in args.store_ids) + ")"
            params = args.store_ids
        templates = [row[0] for row in db.execute(query, params)]
    results: dict[str, tuple[str, int]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for template, support, status_code in pool.map(check, templates):
            results[template] = (support, status_code)
            if not args.quiet:
                print(f"{template}\t{support}\t{status_code}", flush=True)
    with sqlite3.connect(DB) as db:
        for template in templates:
            if args.store_ids:
                db.execute(
                    "UPDATE stores SET search_support=? WHERE product_search_url=? AND id IN (" + ",".join("?" for _ in args.store_ids) + ")",
                    [results[template][0], template, *args.store_ids],
                )
            else:
                db.execute("UPDATE stores SET search_support=? WHERE product_search_url=?", (results[template][0], template))
        if args.store_ids:
            db.execute(
                "UPDATE stores SET search_support='not_configured' WHERE (product_search_url IS NULL OR trim(product_search_url)='') AND id IN (" + ",".join("?" for _ in args.store_ids) + ")",
                args.store_ids,
            )
        else:
            db.execute("UPDATE stores SET search_support='not_configured' WHERE product_search_url IS NULL OR trim(product_search_url)='' ")
        db.commit()
    print(f"Checked search templates: {len(results)}")


if __name__ == "__main__":
    main()
