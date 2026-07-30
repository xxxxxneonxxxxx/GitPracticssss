"""Optional universal browser fallback for JavaScript/session-protected pages."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from .search_prices import HttpResponse, default_request


def _browser_request(url: str, timeout: float, storage_state: str | None = None) -> HttpResponse:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return HttpResponse(0, "", url, error="playwright_not_installed")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context_args = {
                "user_agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124 Safari/537.36",
                "locale": "ru-RU", "viewport": {"width": 1440, "height": 1000},
            }
            if storage_state and Path(storage_state).exists():
                context_args["storage_state"] = storage_state
            context = browser.new_context(**context_args)
            page = context.new_page()
            # Some storefronts stream scripts and never reach DOMContentLoaded
            # promptly.  We only need the initial document to extract markup,
            # so continue after navigation commits rather than treating a slow
            # client-side app as unreachable.
            response = page.goto(url, wait_until="commit", timeout=max(20_000, int(timeout * 2_000)))
            page.wait_for_timeout(1200)
            result = HttpResponse(response.status if response else 200, page.content(), page.url)
            browser.close()
            if result.status in {401, 403}:
                return HttpResponse(result.status, result.text, result.url,
                                    error=f"browser_blocked:{result.status}")
            return result
    except Exception as error:
        return HttpResponse(0, "", url, error=f"browser_error:{error}")


class SmartRequester:
    """HTTP-first requester with an optional universal Playwright fallback."""

    def __init__(self, browser: bool = True, storage_state: str | Path | None = None) -> None:
        self.browser = browser
        self.storage_state = str(storage_state) if storage_state else None

    async def __call__(self, url: str, timeout: float) -> HttpResponse:
        response = await default_request(url, timeout)
        challenged = response.status == 0 or response.status in {401, 403, 429} or bool(
            re.search(r"captcha|verify you are human|enable javascript|robot check|ajaxload\.info|get_jhash|gorizontal-vertikal|noindex,\s*noarchive", response.text, re.I)
        )
        # Chromium cannot recover a host that the operating system failed to
        # resolve. Preserve this useful network diagnosis instead of masking it
        # as a generic browser timeout.
        if response.status == 0 and response.error and re.search(r"resolv|name or service", response.error, re.I):
            return response
        if not self.browser or not challenged:
            return response
        browser_timeout = max(20, timeout * 2)
        try:
            browser_response = await asyncio.wait_for(
                asyncio.to_thread(_browser_request, url, browser_timeout, self.storage_state),
                timeout=browser_timeout + 2,
            )
        except TimeoutError:
            return HttpResponse(0, "", url, error="browser_timeout")
        if browser_response.error == "playwright_not_installed":
            return HttpResponse(response.status, response.text, response.url,
                                error="browser_unavailable:playwright_not_installed")
        if browser_response.error and re.search(r"Page\.content|navigation|changing the content", browser_response.error, re.I):
            return HttpResponse(browser_response.status, browser_response.text, browser_response.url,
                                error="browser_blocked:challenge")
        if not browser_response.error and re.search(
            r"captcha|verify you are human|enable javascript|robot check|ajaxload\.info|get_jhash|gorizontal-vertikal|noindex,\s*noarchive",
            browser_response.text, re.I,
        ):
            return HttpResponse(browser_response.status, browser_response.text, browser_response.url,
                                error="browser_blocked:challenge")
        return browser_response
