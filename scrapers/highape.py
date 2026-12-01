"""
HighApe scraper.

Approach: HighApe renders an ItemList of Event objects in JSON-LD on its
city pages. Items can be either direct Event objects or wrapped in ListItem.
Coverage is strong in Mumbai, Bangalore, Pune, Hyderabad; absent in Delhi,
Chandigarh, Gurgaon (city pages exist but return no events).
"""
from __future__ import annotations
import json
import logging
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


class HighApeScraper(BaseScraper):
    name = "highape"
    base = "https://www.highape.com"

    async def scrape_city(self, city: str) -> AsyncIterator[dict]:
        slug = CITY_SLUGS.get(city.lower(), city.lower())
        url = f"{self.base}/{slug}"
        log.info("[highape] scraping %s -> %s", city, url)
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
            "price_min": None,
            "price_max": None,
            "currency": "INR",
            "is_free": 0,
            "image_url": image,
            "raw": ev,
        }
