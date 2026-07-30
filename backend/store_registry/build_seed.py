#!/usr/bin/env python3
"""Build a small Russian store registry from OpenStreetMap Overpass data."""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)


@dataclass(frozen=True)
class CityArea:
    city: str
    region: str
    bbox: tuple[float, float, float, float]


CITY_AREAS = (
    CityArea("Moscow", "Moscow", (55.55, 37.30, 55.95, 37.90)),
    CityArea("Saint Petersburg", "Saint Petersburg", (59.75, 30.05, 60.12, 30.65)),
    CityArea("Novosibirsk", "Novosibirsk Oblast", (54.80, 82.70, 55.25, 83.25)),
    CityArea("Yekaterinburg", "Sverdlovsk Oblast", (56.65, 60.35, 57.00, 60.85)),
    CityArea("Kazan", "Republic of Tatarstan", (55.60, 48.80, 55.95, 49.35)),
    CityArea("Nizhny Novgorod", "Nizhny Novgorod Oblast", (56.15, 43.70, 56.45, 44.20)),
    CityArea("Chelyabinsk", "Chelyabinsk Oblast", (54.95, 60.35, 55.35, 61.00)),
    CityArea("Samara", "Samara Oblast", (53.05, 49.70, 53.40, 50.45)),
    CityArea("Omsk", "Omsk Oblast", (54.75, 72.90, 55.25, 73.75)),
    CityArea("Rostov-on-Don", "Rostov Oblast", (47.05, 39.45, 47.40, 40.05)),
    CityArea("Ufa", "Republic of Bashkortostan", (54.55, 55.65, 54.95, 56.25)),
    CityArea("Krasnoyarsk", "Krasnoyarsk Krai", (55.80, 92.55, 56.20, 93.25)),
    CityArea("Perm", "Perm Krai", (57.80, 55.75, 58.25, 56.55)),
    CityArea("Voronezh", "Voronezh Oblast", (51.50, 39.00, 51.85, 39.45)),
    CityArea("Volgograd", "Volgograd Oblast", (48.45, 44.25, 49.00, 44.75)),
    CityArea("Tomsk", "Tomsk Oblast", (56.35, 84.70, 56.65, 85.15)),
)


STORE_COLUMNS = (
    "id",
    "name",
    "brand",
    "category",
    "country",
    "region",
    "city",
    "address",
    "latitude",
    "longitude",
    "website",
    "product_search_url",
    "search_support",
    "phone",
    "opening_hours",
    "osm_id",
    "source",
    "updated_at",
)


def build_query(area: CityArea, result_limit: int = 100) -> str:
    south, west, north, east = area.bbox
    return f"""[out:json][timeout:15];
node[\"shop\"][\"name\"]({south},{west},{north},{east});
out {result_limit};
"""


def fetch_overpass(query: str, attempts: int = 3) -> dict[str, Any]:
    body = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_error: Exception | None = None

    for attempt in range(attempts):
        endpoint = OVERPASS_ENDPOINTS[attempt % len(OVERPASS_ENDPOINTS)]
        request = urllib.request.Request(
            endpoint,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "StoreRegistryPrototype/0.1",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return json.load(response)
        except Exception as error:  # network errors vary by platform
            last_error = error
            time.sleep(1.5 * (attempt + 1))

    raise RuntimeError(f"Overpass request failed: {last_error}")


def normalize_website(tags: dict[str, str]) -> str | None:
    website = tags.get("contact:website") or tags.get("website") or tags.get("url")
    if not website:
        return None
    website = website.strip()
    if website.startswith("www."):
        return f"https://{website}"
    return website


def build_address(tags: dict[str, str], fallback_city: str) -> str | None:
    if tags.get("addr:full"):
        return tags["addr:full"].strip()

    street = tags.get("addr:street")
    house = tags.get("addr:housenumber")
    city = tags.get("addr:city") or fallback_city
    postcode = tags.get("addr:postcode")
    street_address = " ".join(part for part in (street, house) if part)
    parts = [part for part in (postcode, city, street_address) if part]
    return ", ".join(parts) or None


def element_coordinates(element: dict[str, Any]) -> tuple[float | None, float | None]:
    if "lat" in element and "lon" in element:
        return float(element["lat"]), float(element["lon"])
    center = element.get("center") or {}
    if "lat" in center and "lon" in center:
        return float(center["lat"]), float(center["lon"])
    return None, None


def element_to_store(
    element: dict[str, Any], area: CityArea, updated_at: str
) -> dict[str, Any] | None:
    tags = element.get("tags") or {}
    name = (tags.get("name") or "").strip()
    category = (tags.get("shop") or "").strip()
    if not name or not category:
        return None

    latitude, longitude = element_coordinates(element)
    return {
        "name": name,
        "brand": (tags.get("brand") or tags.get("operator") or "").strip() or None,
        "category": category,
        "country": "RU",
        "region": area.region,
        "city": tags.get("addr:city") or area.city,
        "address": build_address(tags, area.city),
        "latitude": latitude,
        "longitude": longitude,
        "website": normalize_website(tags),
        "product_search_url": None,
        "search_support": None,
        "phone": (tags.get("contact:phone") or tags.get("phone") or "").strip() or None,
        "opening_hours": (tags.get("opening_hours") or "").strip() or None,
        "osm_id": f"{element.get('type', 'unknown')}/{element['id']}",
        "source": "openstreetmap",
        "updated_at": updated_at,
    }


def collect_stores(
    target: int,
    max_cities: int | None = None,
    per_city_override: int | None = None,
) -> list[dict[str, Any]]:
    stores: list[dict[str, Any]] = []
    seen_osm_ids: set[str] = set()
    updated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    # A compact seed should not require dozens of calls to a public endpoint.
    # Five to eight cities still give useful regional variety for an MVP.
    per_city = per_city_override or min(50, max(25, (target // 5) + 5))

    areas = CITY_AREAS[:max_cities] if max_cities else CITY_AREAS
    for area in areas:
        print(f"Fetching stores in {area.city}...", flush=True)
        try:
            payload = fetch_overpass(
                build_query(area, result_limit=max(100, per_city * 2))
            )
        except RuntimeError as error:
            print(f"Skipped {area.city}: {error}", flush=True)
            continue
        city_stores: list[dict[str, Any]] = []
        for element in payload.get("elements", []):
            store = element_to_store(element, area, updated_at)
            if not store or store["osm_id"] in seen_osm_ids:
                continue
            seen_osm_ids.add(store["osm_id"])
            city_stores.append(store)

        # Prefer records with websites because they are useful for product search.
        city_stores.sort(
            key=lambda store: (
                store["website"] is None,
                store["address"] is None,
                store["name"].casefold(),
            )
        )
        stores.extend(city_stores[:per_city])
        print(f"Collected {len(stores)}/{target}", flush=True)
        if len(stores) >= target:
            break

    return stores[:target]


def create_database(db_path: Path, schema_path: Path, stores: Iterable[dict[str, Any]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    schema = schema_path.read_text(encoding="utf-8")
    records = list(stores)
    for record in records:
        record.setdefault("product_search_url", None)
        record.setdefault("search_support", None)

    with sqlite3.connect(db_path) as connection:
        connection.executescript(schema)
        connection.execute("DELETE FROM stores")
        connection.executemany(
            """
            INSERT INTO stores (
                name, brand, category, country, region, city, address,
                latitude, longitude, website, phone, opening_hours,
                product_search_url,
                search_support,
                osm_id, source, updated_at
            ) VALUES (
                :name, :brand, :category, :country, :region, :city, :address,
                :latitude, :longitude, :website, :phone, :opening_hours,
                :product_search_url,
                :search_support,
                :osm_id, :source, :updated_at
            )
            """,
            records,
        )


def export_csv(db_path: Path, csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as connection, csv_path.open(
        "w", encoding="utf-8", newline=""
    ) as output:
        connection.row_factory = sqlite3.Row
        writer = csv.DictWriter(output, fieldnames=STORE_COLUMNS)
        writer.writeheader()
        for row in connection.execute("SELECT * FROM stores ORDER BY id"):
            writer.writerow(dict(row))


def parse_args() -> argparse.Namespace:
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=200)
    parser.add_argument("--max-cities", type=int)
    parser.add_argument("--per-city", type=int)
    parser.add_argument("--db", type=Path, default=base_dir / "data" / "stores.db")
    parser.add_argument("--csv", type=Path, default=base_dir / "data" / "stores.csv")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not 1 <= args.target <= 1000:
        raise SystemExit("--target must be between 1 and 1000")

    base_dir = Path(__file__).resolve().parent
    stores = collect_stores(args.target, args.max_cities, args.per_city)
    if not stores:
        raise SystemExit("No stores were collected")
    if len(stores) < args.target:
        print(
            f"Warning: collected {len(stores)} stores; requested {args.target}",
            flush=True,
        )

    create_database(args.db, base_dir / "schema.sql", stores)
    export_csv(args.db, args.csv)
    websites = sum(store["website"] is not None for store in stores)
    print(f"Created {args.db} with {len(stores)} stores ({websites} with websites)")
    print(f"Exported {args.csv}")


if __name__ == "__main__":
    main()
