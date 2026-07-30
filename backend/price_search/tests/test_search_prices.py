import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from price_search.search_prices import HttpResponse, PriceSearchService, build_search_url, match_score


PRODUCT = {"name": "Apple iPhone 16 Pro", "brand": "Apple", "model": "A3293",
           "mpn": "MYNG3RX/A", "gtin": "0195949123456", "ean": "195949123456", "upc": None}


def create_db(path: str, stores: list[tuple]) -> None:
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE stores (id INTEGER PRIMARY KEY, name TEXT, brand TEXT, category TEXT, country TEXT, region TEXT, city TEXT, product_search_url TEXT)")
        db.executemany("INSERT INTO stores VALUES (?, ?, 'Apple', 'electronics', 'RU', 'Moscow', 'Moscow', ?)", stores)


class SearchTests(unittest.TestCase):
    def test_embedded_datalayer_offer(self):
        html = '''<script>dataLayer = [{"ecommerce":{"impressions":[{"id":"02171372","name":"27 Xiaomi A27i 2026","price":11130,"category":"Монитор"}]}}];</script>'''
        async def request(url, timeout):
            return HttpResponse(200, html, url)
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "stores.db")
            create_db(db, [(1, "OLDI", "https://oldi.test/search?q={query}")])
            result = asyncio.run(PriceSearchService(db, requester=request).search(
                {**PRODUCT, "name": "Монитор Xiaomi 27 A27i 2026", "brand": "Xiaomi", "model": None, "mpn": None, "category": "electronics"}, "RU", "Moscow", "Moscow"
            ))
            self.assertEqual(result["offers"][0]["price"], 11130.0)
            self.assertEqual(result["offers"][0]["source"], "embedded-json")

    def test_url_encoding_and_placeholders(self):
        url = build_search_url("https://x.test/search?q={query}&id={gtin}", PRODUCT)
        self.assertIn("Apple%20iPhone%2016%20Pro", url)
        self.assertIn("0195949123456", url)

    def test_exact_gtin_and_mpn_brand(self):
        html = '''<script type="application/ld+json">{"@type":"Product","name":"iPhone 16 Pro","brand":{"name":"Apple"},"gtin13":"0195949123456","offers":{"price":89990,"priceCurrency":"RUB","availability":"InStock"}}</script>'''
        html_mpn = '''<script type="application/ld+json">{"@type":"Product","name":"iPhone 16 Pro","brand":{"name":"Apple"},"model":"A3293","mpn":"MYNG3RX/A","offers":{"price":90990}}</script>'''

        async def request(url, timeout):
            return HttpResponse(200, html if "1" in url else html_mpn, url)

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "stores.db")
            create_db(db, [(1, "One", "https://one.test/?id={gtin}"), (2, "Two", "https://two.test/?id={mpn}")])
            result = asyncio.run(PriceSearchService(db, requester=request).search(PRODUCT, "RU", "Moscow", "Moscow"))
            self.assertEqual([o["price"] for o in result["offers"]], [89990.0, 90990.0])
            self.assertEqual(result["offers"][0]["confidence"], 1.0)

    def test_title_identifiers_reject_another_configuration(self):
        product = {"name": "MacBook Air A3240", "brand": "Apple", "model": "A3240", "mpn": "MC6C4LL/A"}
        exact_title = {"name": "Apple MacBook Air A3240 [MC6C4LL/A]", "brand": "Apple"}
        another_configuration = {"name": "Apple MacBook Air A3240 [MC6D4LL/A]", "brand": "Apple"}
        another_model = {"name": "Apple MacBook Air A3241 [MC6C4LL/A]", "brand": "Apple"}
        self.assertEqual(match_score(product, exact_title), 0.95)
        self.assertEqual(match_score(product, another_configuration), 0.0)
        self.assertEqual(match_score(product, another_model), 0.0)

    def test_region_selection_and_unconfigured(self):
        async def request(url, timeout):
            return HttpResponse(200, "", url)
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "stores.db")
            create_db(db, [(1, "Configured", None), (2, "Search", "https://x.test/?q={query}")])
            result = asyncio.run(PriceSearchService(db, requester=request).search(PRODUCT, "RU", "Moscow", "Moscow"))
            self.assertEqual(len(result["failed_stores"]), 2)
            self.assertEqual(result["failed_stores"][0]["status"], "search_not_configured")

    def test_cache_avoids_second_request(self):
        calls = []
        async def request(url, timeout):
            calls.append(url)
            return HttpResponse(200, '<script type="application/ld+json">{"@type":"Product","name":"Apple iPhone 16 Pro","brand":"Apple","gtin":"0195949123456","offers":{"price":1}}</script>', url)
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "stores.db")
            create_db(db, [(1, "Search", "https://x.test/?q={gtin}")])
            service = PriceSearchService(db, requester=request)
            asyncio.run(service.search(PRODUCT, "RU", "Moscow", "Moscow"))
            asyncio.run(service.search(PRODUCT, "RU", "Moscow", "Moscow"))
            self.assertEqual(len(calls), 1)

    def test_timeout_and_403(self):
        async def request(url, timeout):
            if "/1/" in url:
                raise asyncio.TimeoutError("slow")
            return HttpResponse(403, "", url)
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "stores.db")
            create_db(db, [(1, "Slow", "https://x.test/1/{gtin}"), (2, "Blocked", "https://x.test/2/{gtin}")])
            result = asyncio.run(PriceSearchService(db, requester=request).search(PRODUCT, "RU", "Moscow", "Moscow"))
            statuses = {item["store_id"]: item["status"] for item in result["failed_stores"]}
            self.assertEqual(statuses, {1: "timeout", 2: "blocked"})

    def test_batches_of_ten_and_price_history(self):
        active = 0
        max_active = 0

        async def request(url, timeout):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.002)
            active -= 1
            return HttpResponse(200, '<script type="application/ld+json">{"@type":"Product","name":"iPhone 16 Pro","brand":"Apple","gtin":"0195949123456","offers":{"price":1}}</script>', url)

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "stores.db")
            create_db(db, [(index, f"Store {index}", f"https://{index}.test/?q={{gtin}}") for index in range(1, 13)])
            history = Path(tmp) / "products.db"
            service = PriceSearchService(db, requester=request, batch_size=10, batch_pause=0, products_db_path=history)
            result = asyncio.run(service.search(PRODUCT, "RU", "Moscow", "Moscow"))
            self.assertEqual(len(result["offers"]), 12)
            self.assertLessEqual(max_active, 10)
            with sqlite3.connect(history) as history_db:
                self.assertEqual(history_db.execute("SELECT count(*) FROM products").fetchone()[0], 1)
                self.assertEqual(history_db.execute("SELECT count(*) FROM price_history").fetchone()[0], 12)


if __name__ == "__main__":
    unittest.main()
