#!/usr/bin/env python3
"""Open a visible Playwright browser, let the user log in, save cookies/state."""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="https://www.dns-shop.ru/")
    parser.add_argument("--output", type=Path, default=Path("browser-state.json"))
    args = parser.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit("Install browser dependencies first: sh backend/price_search/setup_browser.sh")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        context = browser.new_context(locale="ru-RU", viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        page.goto(args.url, wait_until="domcontentloaded")
        input("Log in / pass the site check in the browser, then press Enter here... ")
        context.storage_state(path=str(args.output))
        browser.close()
    print(f"Saved browser state to {args.output}")
