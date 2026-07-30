#!/bin/sh
set -eu
PYTHONPATH="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)" \
  python3 -m price_search.run_url_tests "$@"
