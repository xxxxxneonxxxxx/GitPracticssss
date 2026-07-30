#!/usr/bin/env python3
"""CLI for searching product prices in configured store search endpoints."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

PLACEHOLDERS = ("identifier", "gtin", "ean", "upc", "mpn", "model", "query")
TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504}
ID_FIELDS = ("gtin", "ean", "upc")
PARSER_VERSION = "5"


def clean(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def product_identifier(product: dict[str, Any]) -> str:
    for field in ("gtin", "ean", "upc", "mpn", "model", "sku"):
        if clean(product.get(field)):
            return clean(product[field])
    return clean(product.get("name"))


def build_search_url(template: str, product: dict[str, Any]) -> str:
    """Replace supported placeholders with URL-encoded product values."""
    identifier = product_identifier(product)
    parts = [clean(product.get(field)) for field in ("brand", "model", "mpn", "name")]
    query = " ".join(p for p in parts if p) or identifier
    values = {field: clean(product.get(field)) for field in PLACEHOLDERS}
    values.update(identifier=identifier, query=query)
    result = template
    for field, value in values.items():
        result = result.replace("{" + field + "}", urllib.parse.quote(value, safe=""))
    return result


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.jsonld: list[str] = []
        self.meta: dict[str, str] = {}
        self.title = ""
        self._script = False
        self._script_text: list[str] = []
        self._title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        if tag == "script" and data.get("type", "").lower() == "application/ld+json":
            self._script, self._script_text = True, []
        elif tag == "meta":
            key = data.get("property") or data.get("name") or data.get("itemprop")
            if key and data.get("content"):
                self.meta[key.lower()] = data["content"] or ""
        elif tag == "title":
            self._title = True

    def handle_data(self, data: str) -> None:
        if self._script:
            self._script_text.append(data)
        if self._title:
            self.title += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script:
            self.jsonld.append("".join(self._script_text))
            self._script, self._script_text = False, []
        elif tag == "title":
            self._title = False


@dataclass
class HttpResponse:
    status: int
    text: str
    url: str
    error: str | None = None


async def default_request(url: str, timeout: float) -> HttpResponse:
    def request() -> HttpResponse:
        req = urllib.request.Request(url, headers={"User-Agent": "PriceSearch/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return HttpResponse(response.status, response.read().decode("utf-8", "replace"), response.geturl())
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", "replace") if error.fp else ""
            return HttpResponse(error.code, body, url)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            return HttpResponse(0, "", url, error=f"source_request_failed: {error}")
    return await asyncio.to_thread(request)


def normalize(value: Any) -> str:
    return re.sub(r"[^a-z0-9а-яё]", "", clean(value).lower())


def id_normalize(value: Any) -> str:
    return re.sub(r"[^0-9]", "", clean(value))


def identifiers_in_name(value: Any) -> tuple[str, str]:
    """Return conventional model and MPN tokens embedded in a product title."""
    title = clean(value)
    model = re.search(r"\b([A-Z]\d{4,6})\b", title, re.I)
    mpn = re.search(r"\b([A-Z0-9]{5,12}/[A-Z0-9]{1,5})\b", title, re.I)
    return (model.group(1).upper() if model else "", mpn.group(1).upper() if mpn else "")


def walk_objects(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_objects(child)


def parse_price(value: Any) -> float | None:
    match = re.search(r"\d[\d\s.,]*", clean(value).replace("\u00a0", " "))
    if not match:
        return None
    number = match.group(0).replace(" ", "")
    if number.count(",") == 1 and number.count(".") == 0:
        number = number.replace(",", ".")
    else:
        number = number.replace(",", "")
    try:
        return float(number)
    except ValueError:
        return None


def candidate_from_json(item: dict[str, Any], page_url: str) -> dict[str, Any]:
    offers = item.get("offers") or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    brand = item.get("brand")
    brand = brand.get("name") if isinstance(brand, dict) else brand
    gtin = item.get("gtin") or item.get("gtin13") or item.get("gtin14") or item.get("gtin12") or item.get("gtin8")
    return {"name": item.get("name"), "brand": brand, "category": item.get("category"), "model": item.get("model"), "mpn": item.get("mpn"),
            "sku": item.get("sku"), "gtin": gtin, "ean": item.get("ean") or item.get("gtin13"),
            "upc": item.get("upc") or item.get("gtin12"), "price": (offers or {}).get("price") if isinstance(offers, dict) else None,
            "currency": (offers or {}).get("priceCurrency") if isinstance(offers, dict) else None,
            "availability": (offers or {}).get("availability") if isinstance(offers, dict) else None,
            "url": item.get("url") or page_url, "source": "json-ld"}


def parse_candidates(html: str, page_url: str) -> list[dict[str, Any]]:
    parser = PageParser()
    parser.feed(html)
    candidates: list[dict[str, Any]] = []
    for raw in parser.jsonld:
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        for item in walk_objects(data):
            types = item.get("@type", [])
            types = types if isinstance(types, list) else [types]
            if any("Product" in clean(t) for t in types):
                candidates.append(candidate_from_json(item, page_url))
    if candidates:
        return candidates

    # Some stores expose product impressions in analytics state instead of
    # JSON-LD. OLDI is one example: dataLayer = [{ ecommerce: { impressions }}].
    data_layer = re.search(r"\bdataLayer\s*=\s*", html, re.I)
    if data_layer:
        try:
            payload, _ = json.JSONDecoder().raw_decode(html[data_layer.end():])
        except json.JSONDecodeError:
            payload = []
        root = urllib.parse.urlsplit(page_url)
        product_root = urllib.parse.urlunsplit((root.scheme, root.netloc, "", "", ""))
        for item in walk_objects(payload):
            impressions = ((item.get("ecommerce") or {}).get("impressions") or []) if isinstance(item, dict) else []
            if not isinstance(impressions, list):
                continue
            for impression in impressions:
                if not isinstance(impression, dict) or not impression.get("name") or impression.get("price") is None:
                    continue
                product_id = clean(impression.get("id"))
                candidates.append({
                    "name": impression.get("name"), "brand": impression.get("brand"),
                    "model": impression.get("model"), "mpn": impression.get("mpn"), "sku": product_id,
                    "price": impression.get("price"), "currency": impression.get("currency") or "RUB",
                    "availability": impression.get("availability") or "InStock",
                    "url": f"{product_root}/catalog/element/{product_id}/" if product_id else page_url,
                    "source": "embedded-json",
                })
    if candidates:
        return candidates
    meta = parser.meta
    price = meta.get("product:price:amount") or meta.get("og:price:amount") or meta.get("price")
    if price:
        candidates.append({"name": meta.get("og:title") or parser.title, "brand": meta.get("product:brand"),
                           "model": meta.get("product:model"), "mpn": meta.get("product:mpn"),
                           "gtin": meta.get("product:gtin") or meta.get("gtin"), "price": price,
                           "currency": meta.get("product:price:currency") or meta.get("og:price:currency") or "RUB",
                           "availability": meta.get("product:availability"), "url": meta.get("og:url") or page_url,
                           "source": "meta-tags"})
    return candidates


def match_score(product: dict[str, Any], candidate: dict[str, Any]) -> float:
    for field in ID_FIELDS:
        expected, actual = id_normalize(product.get(field)), id_normalize(candidate.get(field))
        if expected and actual and expected == actual:
            return 1.0
    title_model, title_mpn = identifiers_in_name(candidate.get("name"))
    compared = {
        "mpn": candidate.get("mpn") or title_mpn,
        "model": candidate.get("model") or title_model,
    }
    for field in ("mpn", "model"):
        expected, actual = normalize(product.get(field)), normalize(compared[field])
        if expected and actual and expected != actual:
            return 0.0
    expected_brand = normalize(product.get("brand"))
    brand_ok = bool(expected_brand and (
        expected_brand == normalize(candidate.get("brand")) or expected_brand in normalize(candidate.get("name"))
    ))
    if normalize(product.get("mpn")) and normalize(product.get("mpn")) == normalize(compared["mpn"]) and brand_ok:
        return 0.95
    if normalize(product.get("model")) and normalize(product.get("model")) == normalize(compared["model"]) and brand_ok:
        return 0.90
    expected_name = set(re.findall(r"[a-z0-9а-яё]+", clean(product.get("name")).lower()))
    actual_name = set(re.findall(r"[a-z0-9а-яё]+", clean(candidate.get("name")).lower()))
    overlap = len(expected_name & actual_name) / max(len(expected_name), 1)
    return 0.82 if brand_ok and overlap >= 0.6 else 0.0


def availability(value: Any) -> str:
    value = clean(value).lower().replace("https://schema.org/", "")
    if "outofstock" in value or "unavailable" in value:
        return "out_of_stock"
    if "preorder" in value:
        return "preorder"
    return "in_stock" if value in ("", "instock", "in stock", "available") else value


class PriceSearchService:
    def __init__(self, db_path: str | Path, timeout: float = 8, concurrency: int = 10, cache_ttl: int = 900,
                 requester: Callable[[str, float], Awaitable[HttpResponse]] | None = None,
                 batch_size: int = 10, batch_pause: float = 60,
                 products_db_path: str | Path | None = None) -> None:
        self.db_path, self.timeout = str(db_path), timeout
        # Stores are intentionally queried in small, rate-limited waves.
        self.batch_size = max(1, min(batch_size, 10))
        self.concurrency, self.cache_ttl = max(1, min(concurrency, self.batch_size)), cache_ttl
        self.batch_pause = max(0, batch_pause)
        self.products_db_path = Path(products_db_path) if products_db_path else Path(self.db_path).with_name("products.db")
        self.requester = requester or default_request
        self._ensure_schema()
        self._ensure_products_schema()

    def _ensure_schema(self) -> None:
        with sqlite3.connect(self.db_path) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(stores)")}
            if "product_search_url" not in columns:
                db.execute("ALTER TABLE stores ADD COLUMN product_search_url TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS price_cache (
                cache_key TEXT PRIMARY KEY, store_id INTEGER NOT NULL, identifier TEXT NOT NULL,
                region TEXT, payload_json TEXT NOT NULL, checked_at REAL NOT NULL)""")

    def _ensure_products_schema(self) -> None:
        """Create append-only history of offers found during real searches."""
        self.products_db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.products_db_path) as db:
            db.executescript("""
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    identifier TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    brand TEXT,
                    model TEXT,
                    mpn TEXT,
                    gtin TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_id INTEGER NOT NULL REFERENCES products(id),
                    name TEXT NOT NULL,
                    store_id INTEGER NOT NULL,
                    store TEXT NOT NULL,
                    price REAL NOT NULL,
                    currency TEXT NOT NULL,
                    availability TEXT,
                    url TEXT,
                    source TEXT,
                    confidence REAL,
                    searched_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_price_history_product_date
                    ON price_history(product_id, searched_at DESC);
                CREATE INDEX IF NOT EXISTS idx_price_history_store_date
                    ON price_history(store_id, searched_at DESC);
            """)

    def _save_price_history(self, product: dict[str, Any], offers: list[dict[str, Any]]) -> None:
        if not offers:
            return
        searched_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        identifier = product_identifier(product)
        with sqlite3.connect(self.products_db_path) as db:
            db.execute("""
                INSERT INTO products(identifier,name,brand,model,mpn,gtin,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(identifier) DO UPDATE SET
                    name=excluded.name, brand=excluded.brand, model=excluded.model,
                    mpn=excluded.mpn, gtin=excluded.gtin, updated_at=excluded.updated_at
            """, (identifier, clean(product.get("name")), clean(product.get("brand")) or None,
                  clean(product.get("model")) or None, clean(product.get("mpn")) or None,
                  clean(product.get("gtin")) or None, searched_at, searched_at))
            product_id = db.execute("SELECT id FROM products WHERE identifier=?", (identifier,)).fetchone()[0]
            db.executemany("""
                INSERT INTO price_history(product_id,name,store_id,store,price,currency,availability,url,source,confidence,searched_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """, [(product_id, clean(product.get("name")), offer["store_id"], offer["store"], offer["price"],
                    offer.get("currency") or "RUB", offer.get("availability"), offer.get("url"),
                    offer.get("source"), offer.get("confidence"), offer.get("checked_at") or searched_at)
                 for offer in offers])

    def stores(self, country: str, region: str | None, city: str | None, categories: list[str] | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM stores WHERE lower(country)=lower(?)"
        params: list[Any] = [country]
        if region:
            sql += " AND (region IS NULL OR region='' OR lower(region)=lower(?))"
            params.append(region)
        if city:
            sql += " AND (city IS NULL OR city='' OR lower(city)=lower(?))"
            params.append(city)
        if categories:
            sql += " AND lower(category) IN (" + ",".join("?" for _ in categories) + ")"
            params.extend(category.lower() for category in categories)
        with sqlite3.connect(self.db_path) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(sql + " ORDER BY id", params)]

    async def _one(self, store: dict[str, Any], product: dict[str, Any], sem: asyncio.Semaphore) -> dict[str, Any]:
        template = store.get("product_search_url")
        base = {"store_id": store["id"], "store": store["name"]}
        if not template:
            return {**base, "status": "search_not_configured"}
        url = build_search_url(template, product)
        async with sem:
            for attempt in range(2):
                try:
                    response = await asyncio.wait_for(self.requester(url, self.timeout), timeout=self.timeout)
                except (TimeoutError, asyncio.TimeoutError, OSError) as error:
                    if attempt == 0:
                        await asyncio.sleep(0.05)
                        continue
                    return {**base, "status": "timeout", "error": str(error)}
                if response.status in TRANSIENT_STATUS and attempt == 0:
                    await asyncio.sleep(0.05)
                    continue
                if response.status in (401, 403):
                    return {**base, "status": "blocked", "http_status": response.status}
                if response.status >= 400:
                    return {**base, "status": "http_error", "http_status": response.status}
                if re.search(r"captcha|verify you are human|robot check", response.text, re.I):
                    return {**base, "status": "captcha"}
                candidates = parse_candidates(response.text, response.url or url)
                matches = [(match_score(product, c), c) for c in candidates]
                matches = [(score, c) for score, c in matches if score >= 0.8 and parse_price(c.get("price")) is not None]
                if not matches:
                    return {**base, "status": "not_found"}
                score, candidate = max(matches, key=lambda pair: pair[0])
                checked = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                return {**base, "price": parse_price(candidate.get("price")), "currency": candidate.get("currency") or "RUB",
                        "availability": availability(candidate.get("availability")), "url": candidate.get("url") or url,
                        "source": candidate.get("source", "product_page"), "confidence": score, "checked_at": checked}
            return {**base, "status": "failed"}

    def _cache_key(self, store: dict[str, Any], product: dict[str, Any], region: str | None) -> str:
        """Include search configuration so a template change invalidates old results."""
        return json.dumps(
            [PARSER_VERSION, store["id"], product_identifier(product), region or "", store.get("product_search_url") or ""],
            ensure_ascii=False,
        )

    async def search(self, product: dict[str, Any], country: str, region: str | None = None, city: str | None = None) -> dict[str, Any]:
        categories = [clean(product.get("category"))] if clean(product.get("category")) else None
        selected = self.stores(country, region, city, categories)
        now = time.time()
        results: list[dict[str, Any]] = []
        pending: list[tuple[dict[str, Any], str]] = []
        with sqlite3.connect(self.db_path) as db:
            for store in selected:
                key = self._cache_key(store, product, region)
                row = db.execute("SELECT payload_json, checked_at FROM price_cache WHERE cache_key=?", (key,)).fetchone()
                if row and now - row[1] < self.cache_ttl:
                    results.append(json.loads(row[0]))
                elif store.get("product_search_url"):
                    pending.append((store, key))
                else:
                    results.append({"store_id": store["id"], "store": store["name"], "status": "search_not_configured"})
        sem = asyncio.Semaphore(self.concurrency)
        fresh: list[dict[str, Any]] = []
        for offset in range(0, len(pending), self.batch_size):
            batch = pending[offset:offset + self.batch_size]
            fresh.extend(await asyncio.gather(*(self._one(store, product, sem) for store, _ in batch)))
            if offset + self.batch_size < len(pending):
                await asyncio.sleep(self.batch_pause)
        with sqlite3.connect(self.db_path) as db:
            db.executemany("INSERT OR REPLACE INTO price_cache(cache_key,store_id,identifier,region,payload_json,checked_at) VALUES(?,?,?,?,?,?)",
                           [(key, store["id"], product_identifier(product), region, json.dumps(result, ensure_ascii=False), now)
                            for (store, key), result in zip(pending, fresh)])
        offers = sorted((r for r in results + fresh if "price" in r), key=lambda r: r["price"])
        failed = [r for r in results + fresh if "price" not in r]
        # Cached offers were already recorded when fetched; only append fresh
        # observations so history represents actual store checks.
        self._save_price_history(product, [result for result in fresh if "price" in result])
        return {"product": {key: product.get(key) for key in ("name", "brand", "category", "model", "mpn", "gtin")},
                "location": {"country": country, "region": region, "city": city}, "offers": offers, "failed_stores": failed}


def main() -> None:
    base = Path(__file__).resolve().parents[1] / "store_registry" / "data" / "stores.db"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", type=Path, required=True)
    parser.add_argument("--country", required=True)
    parser.add_argument("--region")
    parser.add_argument("--city")
    parser.add_argument("--db", type=Path, default=base)
    parser.add_argument("--timeout", type=float, default=8)
    parser.add_argument("--concurrency", type=int, default=12)
    parser.add_argument("--cache-ttl", type=int, default=900)
    args = parser.parse_args()
    product = json.loads(args.product.read_text(encoding="utf-8"))
    from .browser_adapter import SmartRequester
    result = asyncio.run(PriceSearchService(args.db, args.timeout, args.concurrency, args.cache_ttl,
                                            requester=SmartRequester()).search(product, args.country, args.region, args.city))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
