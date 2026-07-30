# API and frontend

Run from the repository root:

```bash
source .venv-price-search/bin/activate
PYTHONPATH=backend python -m api.server --storage-state browser-state.json
```

Open <http://127.0.0.1:8080>.

To create an authorized browser state interactively:

```bash
PYTHONPATH=backend python -m price_search.capture_browser_state \
  --url https://www.dns-shop.ru/ --output browser-state.json
```

Endpoints:

- `GET /health`
- `POST /api/extract` with `{"url":"..."}`
- `POST /api/search` with `{"url":"...", "country":"RU", "region":"Moscow", "city":"Moscow"}`
- `POST /api/search` can also receive `product` instead of `url`.

`--storage-state` is a Playwright JSON storage-state file containing cookies.
