"""
Eventbrite scraper.

Approach: Eventbrite renders an ItemList of Event objects directly in the
page's JSON-LD on its city discovery URL.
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
    "delhi": "new-delhi",
    "gurgaon": "gurgaon",
    "noida": "noida",
    "mumbai": "mumbai",
    "bangalore": "bangalore",
    "bengaluru": "bangalore",
    "pune": "pune",
    "hyderabad": "hyderabad",
}


class EventbriteScraper(BaseScraper):
    name = "eventbrite"
    base = "https://www.eventbrite.com"

    async def scrape_city(self, city: str) -> AsyncIterator[dict]:
        slug = CITY_SLUGS.get(city.lower(), city.lower())
        url = f"{self.base}/d/india--{slug}/all-events/"
        log.info("[eventbrite] scraping %s -> %s", city, url)
        resp = await self.get(url)
        if not resp:
            return

        soup = BeautifulSoup(resp.text, "lxml")
        for block in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(block.string or "{}")
            except json.JSONDecodeError:
                continue
            nodes = data if isinstance(data, list) else [data]
            for node in nodes:
                if not (isinstance(node, dict) and node.get("@type") == "ItemList"):
                    continue
                for entry in node.get("itemListElement") or []:
                    ev = entry.get("item") if isinstance(entry, dict) and entry.get("@type") == "ListItem" else entry
                    if not isinstance(ev, dict):
                        continue
                    if ev.get("@type") not in ("Event", ["Event"]):
                        continue
                    norm = self._normalize(ev, city)
                    if norm:
                        yield norm

    def _normalize(self, ev: dict, city: str) -> dict | None:
        url = ev.get("url") or ""
        if not url:
            return None

        # Eventbrite ItemList items often don't carry price; offers may appear on detail pages
        offers = ev.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        price_min = price_max = None
        is_free = 0
        currency = "INR"
        if isinstance(offers, dict):
            currency = offers.get("priceCurrency") or "INR"
            raw_price = offers.get("price")
            if raw_price is not None:
                try:
                    p = float(re.sub(r"[^\d.]", "", str(raw_price)) or 0)
                    price_min = price_max = p
                    is_free = 1 if p == 0 else 0
                except ValueError:
                    pass

        loc = ev.get("location") or {}
        if isinstance(loc, list):
            loc = loc[0] if loc else {}
        venue = ""
        if isinstance(loc, dict):
            venue = loc.get("name") or ""
            addr = loc.get("address")
            if isinstance(addr, dict):
                parts = [addr.get("streetAddress"), addr.get("addressLocality")]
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
