"""
Lu.ma scraper.

Approach: Lu.ma renders a schema.org ItemList of Event objects inline
in the city page HTML as JSON-LD. We parse that single block.
"""
from __future__ import annotations
import json
import logging
import re
from typing import AsyncIterator

from bs4 import BeautifulSoup

from .base import BaseScraper

log = logging.getLogger(__name__)

CITY_SLUGS = {
    "chandigarh": "chandigarh",
    "delhi": "delhi",
    "gurgaon": "gurgaon",
    "noida": "noida",
    "mumbai": "mumbai",
    "bangalore": "bangalore",
    "bengaluru": "bangalore",
    "pune": "pune",
    "hyderabad": "hyderabad",
}


class LumaScraper(BaseScraper):
    name = "luma"
    base = "https://luma.com"

    async def scrape_city(self, city: str) -> AsyncIterator[dict]:
        slug = CITY_SLUGS.get(city.lower(), city.lower())
        url = f"{self.base}/{slug}"
        log.info("[luma] scraping %s -> %s", city, url)
        resp = await self.get(url)
        if not resp:
            return

        soup = BeautifulSoup(resp.text, "lxml")
        for block in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(block.string or "{}")
            except json.JSONDecodeError:
                continue
            items = data.get("itemListElement") if isinstance(data, dict) else None
            if not items:
                continue
            for entry in items:
                ev = entry.get("item") if isinstance(entry, dict) else None
                if not isinstance(ev, dict):
                    continue
                t = ev.get("@type")
                if t != "Event" and (not isinstance(t, list) or "Event" not in t):
                    continue
                norm = self._normalize(ev, city)
                if norm:
                    yield norm

    def _normalize(self, ev: dict, city: str) -> dict | None:
        url = ev.get("url") or ev.get("@id") or ""
        if not url:
            return None

        # offers (Lu.ma reports prices in USD; only flag is_free reliably)
        offers = ev.get("offers") or []
        if isinstance(offers, dict):
            offers = [offers]
        is_free = 0
        price_min = price_max = None
        currency = "INR"  # default for display; we keep the original separately
        for o in offers:
            if not isinstance(o, dict):
                continue
            try:
                p = float(o.get("price"))
            except (TypeError, ValueError):
                continue
            if price_min is None or p < price_min:
                price_min = p
            if price_max is None or p > price_max:
                price_max = p
        if price_min == 0 and price_max == 0:
            is_free = 1
            price_min = price_max = None  # show as FREE rather than ₹0

        # location
        loc = ev.get("location") or {}
        if isinstance(loc, list):
            loc = loc[0] if loc else {}
        venue = ""
        if isinstance(loc, dict):
            venue = loc.get("name") or ""
            addr = loc.get("address")
            if isinstance(addr, dict):
                parts = [
                    addr.get("streetAddress"),
                    addr.get("addressLocality"),
                ]
                venue = ", ".join(p for p in [venue] + parts if p)

        image = ev.get("image")
        if isinstance(image, list):
            image = image[0] if image else None
        if isinstance(image, dict):
            image = image.get("url")

        return {
            "id": self.make_id(self.name, url),
            "source": self.name,
            "source_url": url,
            "title": (ev.get("name") or "").strip(),
            "description": (ev.get("description") or "").strip()[:2000],
            "city": city,
            "venue": venue,
            "starts_at": ev.get("startDate"),
            "ends_at": ev.get("endDate"),
            "price_min": price_min,
            "price_max": price_max,
            "currency": currency,
            "is_free": is_free,
            "image_url": image,
            "raw": ev,
        }
