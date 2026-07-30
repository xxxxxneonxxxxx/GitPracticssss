#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
VENV="$ROOT/.venv-price-search"

python3 -m venv "$VENV"
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install -r "$ROOT/backend/price_search/requirements-browser.txt"
"$VENV/bin/python" -m playwright install chromium

echo "Browser environment is ready. Run:"
echo "  source .venv-price-search/bin/activate"
echo "  PYTHONPATH=backend python -m price_search.run_url_tests"
