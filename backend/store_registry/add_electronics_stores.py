#!/usr/bin/env python3
"""Add a compact, OSM-sourced seed of Russian electronics stores.

The script inserts at most 20 physical stores and does not probe their sites.
Search fields remain not_configured until a store-specific source is verified.
"""

from __future__ import annotations

import csv
import argparse
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from build_seed import CityArea, build_address, element_coordinates, fetch_overpass, normalize_website

BASE = Path(__file__).resolve().parent
DB = BASE / "data" / "stores.db"
CSV = BASE / "data" / "stores.csv"
COLUMNS = (
    "id", "name", "brand", "category", "country", "region", "city", "address",
    "latitude", "longitude", "website", "product_search_url", "search_support", "phone",
    "opening_hours", "osm_id", "source", "updated_at",
)
AREAS = (
    CityArea("Moscow", "Moscow", (55.55, 37.30, 55.95, 37.90)),
    CityArea("Saint Petersburg", "Saint Petersburg", (59.75, 30.05, 60.12, 30.65)),
)
# Deliberately excludes DNS, M.Video and Eldorado: they were already in the DB.
NAME_PATTERN = "(ситилинк|технопарк|xiaomi|bork|re:store|restore:|iport|haier|oldi|никс|всёсмарт|samsung|холодильник|румиком|пульт\\.ру|ого!|123\\.ru|техноноут|электрозон)"


def query(area: CityArea) -> str:
    south, west, north, east = area.bbox
    return f'''[out:json][timeout:30];
    nwr["shop"~"^(electronics|computer)$",i]["name"~"{NAME_PATTERN}",i]["website"]
    ({south},{west},{north},{east});
    out center tags;'''


def to_store(element: dict[str, Any], area: CityArea, updated_at: str) -> dict[str, Any] | None:
    tags = element.get("tags") or {}
    name = (tags.get("name") or "").strip()
    website = normalize_website(tags)
    if not name or not website:
        return None
    latitude, longitude = element_coordinates(element)
    return {
        "name": name,
        "brand": (tags.get("brand") or tags.get("operator") or name).strip(),
        "category": "electronics",
        "country": "RU",
        "region": area.region,
        "city": tags.get("addr:city") or area.city,
        "address": build_address(tags, area.city),
        "latitude": latitude,
        "longitude": longitude,
        "website": website,
        "product_search_url": None,
        "search_support": "not_configured",
        "phone": (tags.get("contact:phone") or tags.get("phone") or "").strip() or None,
        "opening_hours": (tags.get("opening_hours") or "").strip() or None,
        "osm_id": f"{element.get('type', 'unknown')}/{element['id']}",
        "source": "openstreetmap",
        "updated_at": updated_at,
    }


def export_csv() -> None:
    with sqlite3.connect(DB) as db, CSV.open("w", encoding="utf-8", newline="") as file:
        db.row_factory = sqlite3.Row
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(dict(row) for row in db.execute("SELECT * FROM stores ORDER BY id"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", choices=("Moscow", "Saint Petersburg"), default="Moscow")
    args = parser.parse_args()
    updated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    candidates: list[dict[str, Any]] = []
    area = next(area for area in AREAS if area.city == args.city)
    for element in fetch_overpass(query(area)).get("elements", []):
        store = to_store(element, area, updated_at)
        if store:
            candidates.append(store)

    # Prefer different brands, then add extra branches, capped at 20.
    candidates.sort(key=lambda item: (item["brand"].casefold(), item["name"].casefold(), item["osm_id"]))
    selected: list[dict[str, Any]] = []
    seen_brands: set[str] = set()
    for store in candidates:
        if store["brand"].casefold() not in seen_brands:
            selected.append(store)
            seen_brands.add(store["brand"].casefold())
    for store in candidates:
        if len(selected) >= 20:
            break
        if store not in selected:
            selected.append(store)
    selected = selected[:20]

    with sqlite3.connect(DB) as db:
        db.executemany(
            '''INSERT OR IGNORE INTO stores (
                name, brand, category, country, region, city, address, latitude, longitude,
                website, product_search_url, search_support, phone, opening_hours, osm_id, source, updated_at
            ) VALUES (
                :name, :brand, :category, :country, :region, :city, :address, :latitude, :longitude,
                :website, :product_search_url, :search_support, :phone, :opening_hours, :osm_id, :source, :updated_at
            )''',
            selected,
        )
        added = db.execute("SELECT changes()").fetchone()[0]
    export_csv()
    print(f"Candidates: {len(candidates)}; selected: {len(selected)}; last insert changes: {added}")
    for store in selected:
        print(f"{store['osm_id']}\t{store['name']}\t{store['city']}\t{store['website']}")


if __name__ == "__main__":
    main()
