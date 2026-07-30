#!/usr/bin/env python3
"""Small dependency-free API and web server for the price search MVP."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from price_search.browser_adapter import SmartRequester
from price_search.search_prices import PriceSearchService
from price_search.extraction_pipeline import extract_product

ROOT = Path(__file__).resolve().parents[2]
DB_DEFAULT = ROOT / "backend" / "store_registry" / "data" / "stores.db"
FRONTEND = ROOT / "frontend" / "index.html"


def product_from_candidate(candidate: dict[str, Any], source_url: str) -> dict[str, Any]:
    return {
        "name": candidate.get("name"), "brand": candidate.get("brand"),
        "model": candidate.get("model"), "mpn": candidate.get("mpn"), "sku": candidate.get("sku"),
        "gtin": candidate.get("gtin"), "gtin_type": None, "ean": candidate.get("ean"),
        "upc": candidate.get("upc"), "source_url": source_url,
        "source": candidate.get("source"), "confidence": 0.98 if candidate.get("source") == "json-ld" else 0.75,
    }


class App:
    def __init__(self, db: Path, storage_state: str | None) -> None:
        self.requester = SmartRequester(storage_state=storage_state)
        self.service = PriceSearchService(db, requester=self.requester)

    async def extract(self, url: str) -> tuple[int, dict[str, Any]]:
        result = await extract_product(url, self.requester, self.service.timeout)
        return (200 if result["status"] == "ok" else 502 if result["status"].startswith(("source_", "browser_")) else 422), result

    async def search(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        product = payload.get("product")
        if not product and payload.get("url"):
            code, extracted = await self.extract(str(payload["url"]))
            if code != 200:
                return code, extracted
            product = extracted["product"]
        if not isinstance(product, dict):
            return 400, {"error": "product or url is required"}
        if not any(product.get(key) for key in ("name", "gtin", "ean", "upc", "mpn", "model")):
            return 400, {"error": "product has no searchable identifiers"}
        result = await self.service.search(product, str(payload.get("country", "RU")), payload.get("region"), payload.get("city"))
        return 200, result


class Handler(BaseHTTPRequestHandler):
    app: App

    def _send(self, code: int, data: Any, content_type: str = "application/json; charset=utf-8") -> None:
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self._send(204, b"")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/health":
            return self._send(200, {"status": "ok"})
        if path in ("/", "/index.html"):
            return self._send(200, FRONTEND.read_bytes(), "text/html; charset=utf-8")
        self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "invalid_json"})
        try:
            if urlparse(self.path).path == "/api/extract":
                code, result = asyncio.run(self.app.extract(str(payload.get("url", ""))))
            elif urlparse(self.path).path == "/api/search":
                code, result = asyncio.run(self.app.search(payload))
            else:
                return self._send(404, {"error": "not_found"})
            self._send(code, result)
        except Exception as error:
            # Never reset the browser connection on a store/parser exception.
            # The frontend can then show the actual failure as JSON.
            self._send(500, {"error": "api_internal_error", "detail": str(error)})

    def log_message(self, format: str, *args: Any) -> None:
        return


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", type=Path, default=DB_DEFAULT)
    parser.add_argument("--storage-state", type=Path, default=os.getenv("PRICE_SEARCH_STORAGE_STATE"))
    args = parser.parse_args()
    Handler.app = App(args.db, str(args.storage_state) if args.storage_state else None)
    # A local development restart should not be delayed by a previous socket
    # remaining in TIME_WAIT after Ctrl+C or an API reload.
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Price search app: http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
