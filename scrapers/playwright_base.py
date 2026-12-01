"""Base class for scrapers that need a real browser (SPAs, Cloudflare).

Most subclasses can share a single browser instance across cities. Cloudflare-
protected sites like BookMyShow trip rate limits after the first request from
the same context, so those subclasses set `fresh_context_per_city = True` and
the helper here gives them a clean browser + context per city, with an
inter-city cool-off.
"""
from __future__ import annotations
import asyncio
import logging
from typing import AsyncIterator

from playwright.async_api import async_playwright, Browser, BrowserContext, Page

from .base import BaseScraper, DEFAULT_HEADERS

log = logging.getLogger(__name__)


class PlaywrightBaseScraper(BaseScraper):
    """Subclasses implement `scrape_from_html(html, city)` and set `path_for(city)`.

    The base handles browser lifecycle, rendering, scrolling, and rate-limit
    avoidance.
    """

    # Override in subclass.
    fresh_context_per_city: bool = False
    inter_city_delay_s: float = 0.0
    scroll_px: int = 2500
    wait_for_idle_ms: int = 8000
    post_scroll_wait_s: float = 1.5

    def __init__(self, timeout: float = 30.0):
        # We don't use httpx here; pass through so BaseScraper.close() works.
        super().__init__(timeout=timeout)
        self._pw = None
        self._browser: Browser | None = None
        self._shared_ctx: BrowserContext | None = None

    async def _ensure_browser(self) -> Browser:
        if self._browser is None:
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(headless=True)
        return self._browser

    async def _new_context(self) -> BrowserContext:
        browser = await self._ensure_browser()
        return await browser.new_context(
            user_agent=DEFAULT_HEADERS["User-Agent"],
            locale="en-IN",
            viewport={"width": 1366, "height": 900},
        )

    async def _render(self, url: str, *, ctx: BrowserContext | None = None) -> str | None:
        """Navigate, wait for network idle, scroll once, return rendered HTML."""
        owned_ctx = False
        if ctx is None:
            if self.fresh_context_per_city or self._shared_ctx is None:
                ctx = await self._new_context()
                if self.fresh_context_per_city:
                    owned_ctx = True
                else:
                    self._shared_ctx = ctx
            else:
                ctx = self._shared_ctx

        page: Page = await ctx.new_page()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            if not resp or resp.status >= 400:
                log.warning("[%s] %s -> status %s", self.name, url, resp.status if resp else "?")
                return None
            try:
                await page.wait_for_load_state("networkidle", timeout=self.wait_for_idle_ms)
            except Exception:
                pass
            if self.scroll_px:
                try:
                    await page.evaluate(f"window.scrollBy(0, {self.scroll_px})")
                    await asyncio.sleep(self.post_scroll_wait_s)
                except Exception:
                    pass
            return await page.content()
        except Exception as e:
            log.warning("[%s] render %s failed: %s", self.name, url, e)
            return None
        finally:
            try: await page.close()
            except Exception: pass
            if owned_ctx:
                try: await ctx.close()
                except Exception: pass

    async def close(self):
        # httpx client cleanup
        await super().close()
        if self._shared_ctx is not None:
            try: await self._shared_ctx.close()
            except Exception: pass
            self._shared_ctx = None
        if self._browser is not None:
            try: await self._browser.close()
            except Exception: pass
            self._browser = None
        if self._pw is not None:
            try: await self._pw.stop()
            except Exception: pass
            self._pw = None

    # --- subclass extension points ----------------------------------------

    def url_for_city(self, city: str) -> str:  # pragma: no cover - override
        raise NotImplementedError

    async def parse(self, html: str, city: str) -> list[dict]:  # pragma: no cover - override
        raise NotImplementedError

    async def scrape_city(self, city: str) -> AsyncIterator[dict]:
        url = self.url_for_city(city)
        if not url:
            return
        log.info("[%s] scraping %s -> %s", self.name, city, url)
        html = await self._render(url)
        if self.inter_city_delay_s:
            await asyncio.sleep(self.inter_city_delay_s)
        if not html:
            return
        events = await self.parse(html, city)
        for ev in events:
            yield ev
