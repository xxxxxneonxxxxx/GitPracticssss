# Price search CLI

The CLI searches only stores selected from `backend/store_registry/data/stores.db`.
Only stores with a verified `product_search_url` are queried; all other selected
stores are reported as `search_not_configured`.

```bash
PYTHONPATH=backend python3 -m price_search.search_prices \
  --product product.json --country RU --region Moscow --city Moscow
```

The URL template may contain `{identifier}`, `{gtin}`, `{ean}`, `{upc}`,
`{mpn}`, `{model}`, or `{query}`. Values are URL-encoded. The cache is stored
in the same SQLite database and expires after 900 seconds by default.

For JavaScript or session-protected stores, install the optional browser
adapter:

```bash
sh backend/price_search/setup_browser.sh
source .venv-price-search/bin/activate
```

The requester uses HTTP first and opens a headless browser only after a 401,
403, 429, or a detected CAPTCHA/JavaScript challenge. It does not bypass
CAPTCHA or authentication.

This application code is proprietary. The store seed remains sourced from
OpenStreetMap and must continue to follow the applicable ODbL attribution and
share-alike requirements.
