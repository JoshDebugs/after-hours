"""
BookMyShow scraper (Playwright-based).

BookMyShow's `/explore/events-{city}` page is React-rendered and protected by
Cloudflare. Vanilla headless Chromium passes the first request from a context
but trips rate limiting on subsequent ones — so we use a fresh browser context
per city, with a small cool-off between cities.

Extraction:
  - JSON-LD ItemList: gives us {name, image, position} for ~10 featured events,
    but the URLs are blank in the markup.
  - DOM anchors `<a href="/events/{slug}/ET{id}">{title}</a>`: gives us
    URLs for ~10-40 events.
  - We use the DOM anchors as the source of truth (URLs are required) and
    enrich with the JSON-LD image where the name matches.
"""
from __future__ import annotations
import json
import logging
import re
from typing import AsyncIterator

from bs4 import BeautifulSoup

from .playwright_base import PlaywrightBaseScraper

log = logging.getLogger(__name__)

CITY_SLUGS = {
    "chandigarh": "chandigarh",
    "delhi": "national-capital-region-ncr",
    "gurgaon": "national-capital-region-ncr",
    "noida": "national-capital-region-ncr",
    "mumbai": "mumbai",
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "pune": "pune",
    "hyderabad": "hyderabad",
}


class BookMyShowScraper(PlaywrightBaseScraper):
    name = "bookmyshow"
    base = "https://in.bookmyshow.com"

    fresh_context_per_city = True
    inter_city_delay_s = 4.0

    def url_for_city(self, city: str) -> str:
        slug = CITY_SLUGS.get(city.lower(), city.lower())
        return f"{self.base}/explore/events-{slug}"

    async def parse(self, html: str, city: str) -> list[dict]:
        # name -> image (from JSON-LD ItemList)
        name_to_image: dict[str, str] = {}
        soup = BeautifulSoup(html, "lxml")
        for block in soup.find_all("script", type="application/ld+json"):
            try:
                d = json.loads(block.string or "{}")
            except json.JSONDecodeError:
                continue
            if not (isinstance(d, dict) and d.get("@type") == "ItemList"):
                continue
            for it in d.get("itemListElement", []):
                if not isinstance(it, dict):
                    continue
                # BMS uses ListItem with name + image at the same level (no "item" wrapper)
                name = it.get("name")
                img = it.get("image")
                if isinstance(img, list):
                    img = img[0] if img else None
                if isinstance(img, dict):
                    img = img.get("url")
                if name and img:
                    name_to_image[name.strip()] = img

        # URL + title pairs from anchors
        seen: set[str] = set()
        out: list[dict] = []
        for m in re.finditer(
            r'<a\s+href="(/events/[a-z0-9-]+/ET\d+)[^"]*"[^>]*>([^<]+)</a>',
            html,
        ):
            path, title = m.group(1), m.group(2).strip()
            if path in seen or not title:
                continue
            seen.add(path)
            full_url = f"{self.base}{path}"
            out.append({
                "id": self.make_id(self.name, full_url),
                "source": self.name,
                "source_url": full_url,
                "title": title,
                "description": "",
                "city": city,
                "venue": "",
                "starts_at": None,
                "ends_at": None,
                "price_min": None,
                "price_max": None,
                "currency": "INR",
                "is_free": 0,
                "image_url": name_to_image.get(title),
                "raw": {"href": path, "title": title},
            })
        return out
