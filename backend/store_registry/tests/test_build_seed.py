import sqlite3
import tempfile
import unittest
from pathlib import Path

from build_seed import CityArea, build_address, create_database, element_to_store


class StoreSeedTests(unittest.TestCase):
    def test_build_address(self):
        tags = {
            "addr:postcode": "634000",
            "addr:street": "Lenina Avenue",
            "addr:housenumber": "1",
        }
        self.assertEqual(
            build_address(tags, "Tomsk"), "634000, Tomsk, Lenina Avenue 1"
        )

    def test_element_to_store(self):
        area = CityArea("Tomsk", "Tomsk Oblast", (0, 0, 1, 1))
        element = {
            "type": "node",
            "id": 42,
            "lat": 56.5,
            "lon": 84.9,
            "tags": {
                "name": "Example Store",
                "shop": "electronics",
                "website": "www.example.test",
            },
        }
        store = element_to_store(element, area, "2026-01-01T00:00:00+00:00")
        self.assertIsNotNone(store)
        assert store is not None
        self.assertEqual(store["osm_id"], "node/42")
        self.assertEqual(store["website"], "https://www.example.test")
        self.assertEqual(store["country"], "RU")

    def test_database_schema(self):
        project_dir = Path(__file__).resolve().parents[1]
        store = {
            "name": "Example Store",
            "brand": None,
            "category": "electronics",
            "country": "RU",
            "region": "Tomsk Oblast",
            "city": "Tomsk",
            "address": None,
            "latitude": 56.5,
            "longitude": 84.9,
            "website": None,
            "phone": None,
            "opening_hours": None,
            "osm_id": "node/42",
            "source": "openstreetmap",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
        with tempfile.TemporaryDirectory() as temporary_dir:
            db_path = Path(temporary_dir) / "stores.db"
            create_database(db_path, project_dir / "schema.sql", [store])
            with sqlite3.connect(db_path) as connection:
                count = connection.execute("SELECT COUNT(*) FROM stores").fetchone()[0]
                self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
