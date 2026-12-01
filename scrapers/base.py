"""Base scraper interface. Each source subclasses this."""
from __future__ import annotations
import asyncio
import hashlib
import logging
from abc import ABC, abstractmethod
from typing import AsyncIterator

import httpx

log = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


class BaseScraper(ABC):
    """Each scraper yields raw event dicts. The agent normalizes + categorizes them."""

    name: str = "base"

    def __init__(self, timeout: float = 20.0):
        self.client = httpx.AsyncClient(
            headers=DEFAULT_HEADERS, timeout=timeout, follow_redirects=True
        )

    async def close(self):
        await self.client.aclose()

    @abstractmethod
    async def scrape_city(self, city: str) -> AsyncIterator[dict]:
        """Yield raw event dicts for a given city. Must include id, source, source_url, title."""
        if False:
            yield {}

    @staticmethod
    def make_id(source: str, url: str) -> str:
        h = hashlib.sha1(f"{source}|{url}".encode("utf-8")).hexdigest()[:16]
        return f"{source}_{h}"

    async def get(self, url: str, **kwargs) -> httpx.Response | None:
        try:
            r = await self.client.get(url, **kwargs)
            r.raise_for_status()
            return r
        except httpx.HTTPError as e:
            log.warning("GET %s failed: %s", url, e)
            return None
