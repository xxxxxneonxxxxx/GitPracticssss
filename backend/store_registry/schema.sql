CREATE TABLE IF NOT EXISTS stores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    brand TEXT,
    category TEXT NOT NULL,
    country TEXT NOT NULL,
    region TEXT,
    city TEXT,
    address TEXT,
    latitude REAL,
    longitude REAL,
    website TEXT,
    product_search_url TEXT,
    search_support TEXT,
    phone TEXT,
    opening_hours TEXT,
    osm_id TEXT UNIQUE,
    source TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_stores_location
    ON stores (country, region, city);

CREATE INDEX IF NOT EXISTS idx_stores_brand
    ON stores (brand);

CREATE INDEX IF NOT EXISTS idx_stores_category
    ON stores (category);

CREATE INDEX IF NOT EXISTS idx_stores_website
    ON stores (website);
