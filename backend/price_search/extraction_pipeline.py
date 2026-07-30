"""URL-independent product extraction cascade.

The URL starts the request only. Product data is taken from page payloads and
markup, with browser automation supplied by the requester when required.
"""

from __future__ import annotations

import json
import html as html_lib
import re
import urllib.parse
from typing import Any, Awaitable, Callable

from .search_prices import HttpResponse, candidate_from_json, parse_candidates, walk_objects


def category_from_url(url: str) -> str | None:
    """Map explicit product terms in a URL slug to the store registry category."""
    slug = urllib.parse.unquote(urllib.parse.urlsplit(url).path).lower()
    categories = {
        "electronics": ("monitor", "монитор", "laptop", "ноутбук", "processor", "процессор", "videocard", "видеокарт", "smartphone", "смартфон", "phone", "телефон", "macbook", "iphone", "tablet", "планшет", "rtx", "geforce", "ryzen"),
        "books": ("book", "книга", "учебник"),
        "sports": ("bike", "велосипед", "ski", "лыжи", "sport", "спорт"),
        "furniture": ("sofa", "диван", "мебель", "стол", "шкаф"),
        "auto": ("tire", "шина", "автомобиль", "запчаст"),
    }
    for category, words in categories.items():
        if any(word in slug for word in words):
            return category
    return None


def _generic_candidates(html: str, page_url: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script\s*>", html, re.I | re.S)
    for raw in scripts:
        raw = raw.strip()
        if not raw.startswith(("{", "[")):
            continue
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        for item in walk_objects(data):
            offers = item.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            name = item.get("name") or item.get("title") or item.get("productName")
            price = item.get("price") or (offers.get("price") if isinstance(offers, dict) else None)
            identifiers = any(item.get(key) for key in ("gtin", "gtin13", "gtin12", "ean", "upc", "mpn", "model", "sku"))
            if name and (price is not None or identifiers):
                if item.get("@type"):
                    found.append(candidate_from_json(item, page_url))
                else:
                    found.append({"name": name, "brand": item.get("brand") or item.get("manufacturer"),
                                  "model": item.get("model"), "mpn": item.get("mpn"), "sku": item.get("sku"),
                                  "gtin": item.get("gtin") or item.get("gtin13") or item.get("gtin12"),
                                  "ean": item.get("ean") or item.get("gtin13"), "upc": item.get("upc") or item.get("gtin12"),
                                  "price": price, "currency": item.get("currency") or item.get("priceCurrency") or "RUB",
                                  "availability": item.get("availability"), "url": item.get("url") or page_url,
                                  "source": "embedded-json"})
    return found


def _dom_candidate(html: str, page_url: str) -> dict[str, Any] | None:
    """Extract a product from common schema.org microdata and visible markup.

    This is deliberately not a store adapter: many shops expose the same
    itemprop/meta and label/value patterns even where they do not publish a
    JSON-LD Product object.
    """
    def text(value: str | None) -> str | None:
        if not value:
            return None
        value = html_lib.unescape(re.sub(r"<[^>]+>", " ", value))
        value = re.sub(r"\s+", " ", value).strip()
        return value or None

    def meta(property_name: str) -> str | None:
        # Attribute order differs between sites, so accept both arrangements.
        escaped = re.escape(property_name)
        patterns = (
            rf'<meta\b[^>]*(?:itemprop|property|name)=["\']{escaped}["\'][^>]*\bcontent=["\']([^"\']+)',
            rf'<meta\b[^>]*\bcontent=["\']([^"\']+)["\'][^>]*(?:itemprop|property|name)=["\']{escaped}["\']',
        )
        for pattern in patterns:
            match = re.search(pattern, html, re.I | re.S)
            if match:
                return text(match.group(1))
        return None

    def labelled_value(*labels: str) -> str | None:
        alternatives = "|".join(re.escape(label) for label in labels)
        # Typical markup: <strong>Модель</strong><span>MacBook Air A3449</span>.
        pattern = rf'<(?:strong|b|dt|div|span)[^>]*>\s*(?:{alternatives})\s*:??\s*</(?:strong|b|dt|div|span)>\s*<(?:span|div|dd|p)[^>]*>(.*?)</(?:span|div|dd|p)>'
        match = re.search(pattern, html, re.I | re.S)
        if match:
            value = text(match.group(1))
            return value if value and len(value) <= 120 else None
        # A conservative fallback for plain "Label: value" product specs.
        plain = text(html) or ""
        match = re.search(rf'(?:{alternatives})\s*[:：]\s*([^|;]+?)(?=\s{{2,}}|\||;|$)', plain, re.I)
        value = text(match.group(1)) if match else None
        return value if value and len(value) <= 120 else None

    title_match = re.search(r"<title[^>]*>(.*?)</title\s*>", html, re.I | re.S)
    title = text(title_match.group(1)) if title_match else None
    h1_match = re.search(r"<h1\b[^>]*>(.*?)</h1\s*>", html, re.I | re.S)
    name = text(h1_match.group(1)) if h1_match else title
    if name:
        # Shop titles regularly append SEO text such as "— купить ...".
        name = re.split(r"\s+[—–-]\s*(?:купить|цена\b|интернет-магазин\b)", name, maxsplit=1, flags=re.I)[0].strip()
    brand = meta("brand") or labelled_value("Бренд", "Производитель")
    model = meta("model") or labelled_value("Модель")
    mpn = meta("mpn") or labelled_value("Вендор код", "Артикул производителя", "Код производителя", "MPN")
    sku = meta("sku") or labelled_value("Артикул", "Код товара")
    gtin = meta("gtin") or meta("gtin13") or meta("ean")
    availability = meta("availability")
    price = meta("price")
    price_match = re.search(r"(\d[\d\s]{2,}(?:[.,]\d{1,2})?)\s*(?:₽|руб(?:\.|лей)?|RUB)", html, re.I)
    price = price or (price_match.group(1) if price_match else None)
    if not name and not price:
        return None
    return {"name": name or urllib.parse.unquote(urllib.parse.urlsplit(page_url).path.rstrip("/").split("/")[-1]).replace("-", " "),
            "brand": brand, "model": model, "mpn": mpn, "sku": sku, "gtin": gtin,
            "price": price, "currency": meta("priceCurrency") or "RUB",
            "availability": availability, "url": page_url, "source": "dom",
            "category": _category_from_markup(html)}


def _category_from_markup(html: str) -> str | None:
    """Use a product type or breadcrumb from the page when its URL is generic."""
    page_text = html_lib.unescape(re.sub(r"<[^>]+>", " ", html)).lower()
    hints = {
        "electronics": ("ноутбук", "монитор", "смартфон", "телефон", "планшет", "видеокарт", "процессор", "бытов"),
        "books": ("книг", "учебник"),
        "sports": ("велосипед", "лыжи", "спорт"),
        "furniture": ("мебел", "диван", "шкаф", "стол"),
        "auto": ("шина", "автозапчаст", "автомобил"),
    }
    for category, words in hints.items():
        if any(word in page_text for word in words):
            return category
    return None


def _identifiers_from_name(name: Any) -> tuple[str | None, str | None]:
    """Find conventional model and manufacturer part numbers in a title.

    This is only a fallback after structured data and specification fields. It
    does not depend on a store, brand, or a particular product page layout.
    """
    value = html_lib.unescape(str(name or ""))
    mpn_match = re.search(r"\b([A-Z0-9]{5,12}/[A-Z0-9]{1,5})\b", value, re.I)
    model_match = re.search(r"\b([A-Z]\d{4,6})\b", value, re.I)
    return (
        model_match.group(1).upper() if model_match else None,
        mpn_match.group(1).upper() if mpn_match else None,
    )


async def extract_product(url: str, requester: Callable[[str, float], Awaitable[HttpResponse]], timeout: float = 8) -> dict[str, Any]:
    response = await requester(url, timeout)
    if response.error and response.error.startswith(("browser_", "source_")):
        return {"status": response.error, "http_status": response.status, "url": url, "product": None}
    if response.status == 0:
        return {"status": response.error or "source_request_failed", "url": url, "product": None}
    if response.status >= 400:
        return {"status": response.error or f"source_http_{response.status}", "http_status": response.status, "url": url, "product": None}
    page_url = response.url or url
    candidates = parse_candidates(response.text, page_url)
    if not candidates:
        candidates = _generic_candidates(response.text, page_url)
    # Meta tags often contain only a title/price. Enrich such partial results
    # from the visible schema.org microdata instead of discarding identifiers
    # present in the product specification table.
    dom = _dom_candidate(response.text, page_url)
    if candidates and dom:
        candidate = candidates[0]
        for key in ("brand", "model", "mpn", "sku", "gtin", "ean", "upc", "category", "availability", "price"):
            if not candidate.get(key) and dom.get(key):
                candidate[key] = dom[key]
        if candidate.get("source") == "meta-tags" and dom.get("name"):
            candidate["name"] = dom["name"]
    elif not candidates and dom:
        candidates = [dom]
    if not candidates:
        return {"status": "product_not_found", "url": url, "product": None}
    candidate = candidates[0]
    inferred_model, inferred_mpn = _identifiers_from_name(candidate.get("name"))
    category = candidate.get("category") or category_from_url(url) or _category_from_markup(response.text)
    return {"status": "ok", "url": url, "product": {
        "name": candidate.get("name"), "brand": candidate.get("brand"), "model": candidate.get("model") or inferred_model,
        "mpn": candidate.get("mpn") or inferred_mpn, "sku": candidate.get("sku"), "gtin": candidate.get("gtin"),
        "gtin_type": None, "ean": candidate.get("ean"), "upc": candidate.get("upc"),
        "category": category,
        "source_url": url, "source": candidate.get("source"),
        "confidence": 0.98 if candidate.get("source") == "json-ld" else 0.90 if candidate.get("source") == "embedded-json" else 0.85 if candidate.get("brand") or candidate.get("mpn") else 0.70,
    }}
