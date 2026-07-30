# Store registry seed

This directory contains a starter registry of 200 physical retail locations in
Russia. Records are fetched on demand from OpenStreetMap through the Overpass
API and stored in SQLite and CSV formats.

## Build the seed

```bash
python3 build_seed.py --target 200
```

To build the current compact seed from the first three configured cities:

```bash
python3 build_seed.py --target 135 --max-cities 3 --per-city 45
```

If an Overpass mirror fails for one city, the importer skips that city and
still writes all successfully collected records.

Generated files:

- `data/stores.db` — SQLite database;
- `data/stores.csv` — portable CSV export.

The importer samples stores from multiple Russian cities and prefers records
that include a website and address. Missing values remain `NULL`; the importer
does not invent contact or location data.

## Example queries

```bash
sqlite3 data/stores.db \
  "SELECT name, category, city, website FROM stores WHERE city = 'Tomsk';"
```

```bash
sqlite3 data/stores.db \
  "SELECT region, COUNT(*) FROM stores GROUP BY region ORDER BY COUNT(*) DESC;"
```

## Data license

The application code may use any license chosen by its owner. The generated
store records come from OpenStreetMap and are subject to the Open Database
License (ODbL). OpenStreetMap attribution must be preserved when the data is
used or displayed.
