#!/usr/bin/env python3
"""Replace the store registry with 150 Russian online stores and verify roots.

Only public storefront URLs are requested.  The check report is stored outside
the table because the schema intentionally has no website-health column.
"""

from __future__ import annotations

import concurrent.futures
import csv
import json
import sqlite3
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
DB = DATA / "stores.db"
CSV = DATA / "stores.csv"
REPORT = DATA / "website_checks.json"
SCHEMA = BASE / "schema.sql"
COLUMNS = (
    "id", "name", "brand", "category", "country", "region", "city",
    "address", "latitude", "longitude", "website", "product_search_url",
    "search_support", "phone", "opening_hours", "osm_id", "source", "updated_at",
)


# Curated official Russian storefronts.  Category is the price-search scope;
# nationwide online stores deliberately have no single region/city/address.
STORES: list[tuple[str, str, str]] = [
    ("Ozon", "https://www.ozon.ru", "marketplace"),
    ("Wildberries", "https://www.wildberries.ru", "marketplace"),
    ("Yandex Market", "https://market.yandex.ru", "marketplace"),
    ("Megamarket", "https://megamarket.ru", "marketplace"),
    ("AliExpress Russia", "https://aliexpress.ru", "marketplace"),
    ("Avito", "https://www.avito.ru", "marketplace"),
    ("Flowwow", "https://flowwow.com", "marketplace"),
    ("DNS", "https://www.dns-shop.ru", "electronics"),
    ("Citilink", "https://www.citilink.ru", "electronics"),
    ("M.Video", "https://www.mvideo.ru", "electronics"),
    ("Eldorado", "https://www.eldorado.ru", "electronics"),
    ("OLDI", "https://www.oldi.ru", "electronics"),
    ("NIX", "https://www.nix.ru", "electronics"),
    ("Regard", "https://www.regard.ru", "electronics"),
    ("Online Trade", "https://www.onlinetrade.ru", "electronics"),
    ("KNS", "https://www.kns.ru", "electronics"),
    ("XCOM", "https://www.xcom-shop.ru", "electronics"),
    ("Kcentr", "https://www.kcentr.ru", "electronics"),
    ("Pleer", "https://www.pleer.ru", "electronics"),
    ("3Logic", "https://www.3logic.ru", "electronics"),
    ("Cstore", "https://www.c-store.ru", "electronics"),
    ("iPort", "https://iport.ru", "electronics"),
    ("re:Store", "https://re-store.ru", "electronics"),
    ("Huawei", "https://consumer.huawei.com/ru", "electronics"),
    ("Xiaomi", "https://mi.com/ru", "electronics"),
    ("Haier", "https://haieronline.ru", "electronics"),
    ("Samsung", "https://www.samsung.com/ru", "electronics"),
    ("LG", "https://www.lg.com/ru", "electronics"),
    ("Tefal", "https://tefal.ru", "electronics"),
    ("Polaris", "https://polaris.ru", "electronics"),
    ("Redmond", "https://redmond.company", "electronics"),
    ("Bork", "https://www.bork.ru", "electronics"),
    ("Hoff", "https://hoff.ru", "furniture"),
    ("Divan.ru", "https://www.divan.ru", "furniture"),
    ("Askona", "https://www.askona.ru", "furniture"),
    ("Ormatek", "https://ormatek.com", "furniture"),
    ("Stolplit", "https://www.stolplit.ru", "furniture"),
    ("Lazurit", "https://lazurit.com", "furniture"),
    ("Shatura", "https://www.shatura.com", "furniture"),
    ("Mnogomebeli", "https://mnogomebeli.com", "furniture"),
    ("BestMebelShop", "https://www.bestmebelshop.ru", "furniture"),
    ("Lemana PRO", "https://lemanapro.ru", "home_improvement"),
    ("Petrovich", "https://petrovich.ru", "home_improvement"),
    ("VseInstrumenti", "https://www.vseinstrumenti.ru", "home_improvement"),
    ("220 Volt", "https://www.220-volt.ru", "home_improvement"),
    ("Krepkom", "https://krepkom.ru", "home_improvement"),
    ("Santehnika Online", "https://santehnika-online.ru", "home_improvement"),
    ("Vprok", "https://www.vprok.ru", "groceries"),
    ("Perekrestok", "https://www.perekrestok.ru", "groceries"),
    ("Pyaterochka Delivery", "https://dostavka.5ka.ru", "groceries"),
    ("Magnit", "https://magnit.ru", "groceries"),
    ("Lenta", "https://lenta.com", "groceries"),
    ("METRO", "https://online.metro-cc.ru", "groceries"),
    ("Azbuka Vkusa", "https://av.ru", "groceries"),
    ("Samokat", "https://samokat.ru", "groceries"),
    ("Yandex Lavka", "https://lavka.yandex.ru", "groceries"),
    ("Spar", "https://myspar.ru", "groceries"),
    ("VkusVill", "https://vkusvill.ru", "groceries"),
    ("Utkonos", "https://www.utkonos.ru", "groceries"),
    ("Chitai-gorod", "https://www.chitai-gorod.ru", "books"),
    ("Book24", "https://book24.ru", "books"),
    ("Labirint", "https://www.labirint.ru", "books"),
    ("My-shop", "https://my-shop.ru", "books"),
    ("LitRes", "https://www.litres.ru", "books"),
    ("Biblio-Globus", "https://www.biblio-globus.ru", "books"),
    ("Mann Ivanov Ferber", "https://www.mann-ivanov-ferber.ru", "books"),
    ("Lamoda", "https://www.lamoda.ru", "fashion"),
    ("Lime", "https://lime-shop.ru", "fashion"),
    ("Befree", "https://befree.ru", "fashion"),
    ("Zolla", "https://zolla.com", "fashion"),
    ("O'STIN", "https://ostin.com", "fashion"),
    ("Sela", "https://www.sela.ru", "fashion"),
    ("Love Republic", "https://loverepublic.ru", "fashion"),
    ("12Storeez", "https://12storeez.com", "fashion"),
    ("Rendez-Vous", "https://www.rendez-vous.ru", "fashion"),
    ("Tsum", "https://www.tsum.ru", "fashion"),
    ("Kari", "https://kari.com", "fashion"),
    ("Respect", "https://respect-shoes.ru", "fashion"),
    ("Modis", "https://modis.ru", "fashion"),
    ("Gloria Jeans", "https://www.gloria-jeans.ru", "fashion"),
    ("Finn Flare", "https://www.finn-flare.ru", "fashion"),
    ("L'Etoile", "https://www.letu.ru", "beauty"),
    ("Rive Gauche", "https://rivegauche.ru", "beauty"),
    ("Golden Apple", "https://goldapple.ru", "beauty"),
    ("Podruzhka", "https://www.podrygka.ru", "beauty"),
    ("Ile de Beaute", "https://iledebeaute.ru", "beauty"),
    ("Randewoo", "https://randewoo.ru", "beauty"),
    ("KrasotkaPro", "https://krasotkapro.ru", "beauty"),
    ("Eapteka", "https://www.eapteka.ru", "pharmacy"),
    ("Zdravcity", "https://zdravcity.ru", "pharmacy"),
    ("Apteka.ru", "https://apteka.ru", "pharmacy"),
    ("Rigla", "https://www.rigla.ru", "pharmacy"),
    ("Stolichki", "https://stolichki.ru", "pharmacy"),
    ("36.6", "https://366.ru", "pharmacy"),
    ("Asna", "https://asna.ru", "pharmacy"),
    ("Sportmaster", "https://www.sportmaster.ru", "sports"),
    ("Kant", "https://www.kant.ru", "sports"),
    ("Trial-Sport", "https://trial-sport.ru", "sports"),
    ("Alpindustria", "https://alpindustria.ru", "sports"),
    ("Desport", "https://desport.ru", "sports"),
    ("Bike Center", "https://bike-centre.ru", "sports"),
    ("Exist", "https://exist.ru", "auto"),
    ("Emex", "https://emex.ru", "auto"),
    ("Autodoc", "https://www.autodoc.ru", "auto"),
    ("Autopiter", "https://autopiter.ru", "auto"),
    ("Kolesa Darom", "https://kolesa-darom.ru", "auto"),
    ("4tochki", "https://4tochki.ru", "auto"),
    ("Shinservice", "https://www.shinservice.ru", "auto"),
    ("Avtoall", "https://www.avtoall.ru", "auto"),
    ("Rossko", "https://rossko.ru", "auto"),
    ("Detmir", "https://www.detmir.ru", "children"),
    ("Akusherstvo", "https://www.akusherstvo.ru", "children"),
    ("Rich Family", "https://richfamily.ru", "children"),
    ("Toy.ru", "https://www.toy.ru", "children"),
    ("4 Lapy", "https://4lapy.ru", "pets"),
    ("Beethoven", "https://www.bethowen.ru", "pets"),
    ("Magizoo", "https://magizoo.ru", "pets"),
    ("Zoopassage", "https://zoopassage.ru", "pets"),
    ("Petshop", "https://www.petshop.ru", "pets"),
    ("Sunlight", "https://sunlight.net", "jewelry"),
    ("585 Gold", "https://www.585zolotoy.ru", "jewelry"),
    ("Sokolov", "https://sokolov.ru", "jewelry"),
    ("Adamas", "https://www.adamas.ru", "jewelry"),
    ("AllTime", "https://www.alltime.ru", "jewelry"),
    ("Pult", "https://www.pult.ru", "audio"),
    ("Doctorhead", "https://doctorhead.ru", "audio"),
    ("Audiomania", "https://www.audiomania.ru", "audio"),
    ("Muztorg", "https://www.muztorg.ru", "music"),
    ("Skifmusic", "https://skifmusic.ru", "music"),
    ("Kuchenland", "https://www.kuchenland.ru", "home"),
    ("Posuda Center", "https://posudacenter.ru", "home"),
    ("Domovoy", "https://www.domovoy.ru", "home"),
    ("Galamart", "https://galamart.ru", "home"),
    ("Fix Price", "https://fix-price.com", "home"),
    ("Komus", "https://www.komus.ru", "office"),
    ("OfficeMag", "https://www.officemag.ru", "office"),
    ("Brauberg", "https://brauberg.ru", "office"),
    ("Kantata", "https://www.kantata.ru", "food"),
    ("Krasnoe & Beloe", "https://krasnoeibeloe.ru", "groceries"),
    ("WineStyle", "https://winestyle.ru", "food"),
    ("SimpleWine", "https://simplewine.ru", "food"),
    ("OGO!", "https://ogo1.ru", "electronics"),
    ("Tekhnonout", "https://tekhnonout.ru", "electronics"),
    ("Electrozon", "https://electrozon.ru", "electronics"),
    ("F5IT", "https://f5it.ru", "electronics"),
    ("VseMayki", "https://www.vsemayki.ru", "fashion"),
    ("Baon", "https://baon.ru", "fashion"),
    ("Zenden", "https://zenden.ru", "fashion"),
    ("Ralf Ringer", "https://ralf.ru", "fashion"),
    ("ECCO", "https://www.ecco.ru", "fashion"),
]


def check_website(store: tuple[str, str, str]) -> dict[str, object]:
    name, website, _ = store
    request = urllib.request.Request(website, headers={"User-Agent": "PriceSearchRegistry/1.0"})
    try:
        context = ssl.create_default_context()
        with urllib.request.urlopen(request, timeout=12, context=context) as response:
            return {"name": name, "website": website, "status": response.status,
                    "final_url": response.geturl(), "state": "accessible" if response.status < 400 else "http_error"}
    except urllib.error.HTTPError as error:
        return {"name": name, "website": website, "status": error.code, "final_url": website,
                "state": "blocked" if error.code in (401, 403, 429) else "http_error"}
    except Exception as error:
        return {"name": name, "website": website, "status": 0, "final_url": website,
                "state": "unreachable", "error": str(error)}


def main() -> None:
    if len(STORES) != 150:
        raise SystemExit(f"Registry must contain exactly 150 stores, got {len(STORES)}")
    if len({url for _, url, _ in STORES}) != len(STORES):
        raise SystemExit("Registry contains duplicate websites")

    DATA.mkdir(parents=True, exist_ok=True)
    checked_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as executor:
        checks = list(executor.map(check_website, STORES))
    status_by_website = {str(item["website"]): str(item["state"]) for item in checks}

    records = []
    for index, (name, website, category) in enumerate(STORES, start=1):
        records.append({
            "id": index, "name": name, "brand": name, "category": category,
            "country": "RU", "region": None, "city": None, "address": None,
            "latitude": None, "longitude": None, "website": website,
            "product_search_url": None, "search_support": status_by_website[website],
            "phone": None, "opening_hours": None, "osm_id": f"web:{index}",
            "source": "official_website", "updated_at": checked_at,
        })

    with sqlite3.connect(DB) as db:
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        db.execute("DELETE FROM price_cache") if db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='price_cache'").fetchone() else None
        db.execute("DELETE FROM stores")
        db.executemany(
            """INSERT INTO stores (id,name,brand,category,country,region,city,address,latitude,longitude,website,product_search_url,search_support,phone,opening_hours,osm_id,source,updated_at)
               VALUES (:id,:name,:brand,:category,:country,:region,:city,:address,:latitude,:longitude,:website,:product_search_url,:search_support,:phone,:opening_hours,:osm_id,:source,:updated_at)""",
            records,
        )

    with CSV.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(records)
    REPORT.write_text(json.dumps({"checked_at": checked_at, "results": checks}, ensure_ascii=False, indent=2), encoding="utf-8")

    summary: dict[str, int] = {}
    for check in checks:
        state = str(check["state"])
        summary[state] = summary.get(state, 0) + 1
    print(json.dumps({"stores": len(records), "website_checks": summary, "report": str(REPORT)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
