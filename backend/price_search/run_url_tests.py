#!/usr/bin/env python3
"""Integration smoke-test: extract products from URLs and run price search."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from .search_prices import PriceSearchService
from .browser_adapter import SmartRequester
from .extraction_pipeline import extract_product

DEFAULT_URLS = [
    "https://www.dns-shop.ru/product/387715cffa5ed21a/136-noutbuk-apple-macbook-air-m4-cernyj/",
    "https://www.dns-shop.ru/product/701949711f27d9cb/videokarta-palit-geforce-rtx-5060-dual-ne75060019p1-gb2063d/",
    "https://www.dns-shop.ru/product/104767799cdfd582/processor-amd-ryzen-7-9800x3d-oem/",
]


def normalize_candidate(candidate: dict, source_url: str) -> dict:
    return {
        "name": candidate.get("name"), "brand": candidate.get("brand"),
        "model": candidate.get("model"), "mpn": candidate.get("mpn"),
        "sku": candidate.get("sku"), "gtin": candidate.get("gtin"),
        "gtin_type": None, "ean": candidate.get("ean"), "upc": candidate.get("upc"),
        "source_url": source_url, "source": candidate.get("source"),
        "confidence": 0.98 if candidate.get("source") == "json-ld" else 0.75,
    }


async def run(urls: list[str], db: Path, country: str, region: str | None, city: str | None) -> dict:
    requester = SmartRequester()
    service = PriceSearchService(db, requester=requester)
    tests = []
    for url in urls:
        extraction = {"url": url, "status": "extraction_failed", "product": None, "search": None}
        try:
            extracted = await extract_product(url, requester, service.timeout)
            extraction["status"] = extracted["status"]
            extraction["product"] = extracted.get("product")
            if extracted.get("product"):
                extraction["search"] = await service.search(extracted["product"], country, region, city)
        except Exception as error:  # smoke-test should report one failed URL and continue
            extraction["error"] = str(error)
        tests.append(extraction)
    return {"tests": tests}


def main() -> None:
    base = Path(__file__).resolve().parents[1] / "store_registry" / "data" / "stores.db"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("urls", nargs="*", default=DEFAULT_URLS)
    parser.add_argument("--db", type=Path, default=base)
    parser.add_argument("--country", default="RU")
    parser.add_argument("--region", default="Moscow")
    parser.add_argument("--city", default="Moscow")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = asyncio.run(run(args.urls, args.db, args.country, args.region, args.city))
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
