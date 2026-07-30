import asyncio
import unittest

from price_search.extraction_pipeline import extract_product
from price_search.search_prices import HttpResponse


class ExtractionPipelineTests(unittest.TestCase):
    def test_embedded_json_after_jsonld(self):
        html = '''<html><script type="application/json">{"productName":"Widget X","brand":"Acme","mpn":"WX-1","price":123}</script></html>'''
        async def request(url, timeout):
            return HttpResponse(200, html, url)
        result = asyncio.run(extract_product("https://shop.test/p", request))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["product"]["mpn"], "WX-1")
        self.assertEqual(result["product"]["source"], "embedded-json")

    def test_dom_fallback(self):
        html = "<html><head><title>Widget X — 1 299 ₽</title></head><body></body></html>"
        async def request(url, timeout):
            return HttpResponse(200, html, url)
        result = asyncio.run(extract_product("https://shop.test/widget-x", request))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["product"]["source"], "dom")

    def test_category_from_url(self):
        async def request(url, timeout):
            return HttpResponse(200, '<html><title>Product</title><div>1 299 ₽</div></html>', url)
        result = asyncio.run(extract_product("https://shop.test/product/processor-amd-ryzen-7", request))
        self.assertEqual(result["product"]["category"], "electronics")

    def test_microdata_and_product_specs(self):
        html = '''<html><head><title>Ноутбук Apple MacBook Air A3449 MDHC4LL/A 13.6&quot; — купить</title>
        <meta itemprop="brand" content="Apple"><meta itemprop="price" content="156240"></head>
        <body><nav>Ноутбуки, моноблоки / Ноутбук Apple</nav>
        <h1 itemprop="name">Ноутбук Apple MacBook Air A3449 MDHC4LL/A 13.6&quot;</h1>
        <strong>Модель</strong><span>MacBook Air A3449</span>
        <strong>Вендор код</strong><span>MDHC4LL/A</span></body></html>'''
        async def request(url, timeout):
            return HttpResponse(200, html, url)
        result = asyncio.run(extract_product("https://shop.test/catalog/element/02172897/", request))
        product = result["product"]
        self.assertEqual(product["brand"], "Apple")
        self.assertEqual(product["model"], "MacBook Air A3449")
        self.assertEqual(product["mpn"], "MDHC4LL/A")
        self.assertEqual(product["category"], "electronics")
        self.assertNotIn("&quot;", product["name"])

    def test_identifiers_from_title_when_markup_omits_them(self):
        html = '''<html><head><title>Ноутбук Apple MacBook Air A3240 13.6&quot; [mc6c4ll/a]</title></head>
        <body><h1>Ноутбук Apple MacBook Air A3240 13.6&quot; [mc6c4ll/a]</h1></body></html>'''
        async def request(url, timeout):
            return HttpResponse(200, html, url)
        result = asyncio.run(extract_product("https://shop.test/macbook-air", request))
        self.assertEqual(result["product"]["model"], "A3240")
        self.assertEqual(result["product"]["mpn"], "MC6C4LL/A")


if __name__ == "__main__":
    unittest.main()
