"""
Insider.in scraper.

Approach: Insider.in is a Next.js app and embeds event data in a
<script id="__NEXT_DATA__"> JSON blob. Reading that is much more reliable
than parsing the rendered HTML.

Note: site structure changes occasionally. If this stops yielding events,
inspect __NEXT_DATA__ on a city page and adjust the path in _walk_for_events.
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
    "delhi": "delhi-ncr",
    "gurgaon": "delhi-ncr",
    "noida": "delhi-ncr",
    "mumbai": "mumbai",
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "pune": "pune",
    "hyderabad": "hyderabad",
}


class InsiderScraper(BaseScraper):
    name = "insider"
    base = "https://insider.in"

    async def scrape_city(self, city: str) -> AsyncIterator[dict]:
        slug = CITY_SLUGS.get(city.lower(), city.lower())
        url = f"{self.base}/{slug}"
        log.info("[insider] scraping %s -> %s", city, url)
        resp = await self.get(url)
        if not resp:
            return

        soup = BeautifulSoup(resp.text, "lxml")
        next_data_tag = soup.find("script", id="__NEXT_DATA__")
        if not next_data_tag or not next_data_tag.string:
            log.warning("[insider] __NEXT_DATA__ missing for %s", city)
            return

        try:
            data = json.loads(next_data_tag.string)
        except json.JSONDecodeError:
            log.warning("[insider] could not parse __NEXT_DATA__")
            return

        for ev in self._walk_for_events(data):
            norm = self._normalize(ev, city)
            if norm:
                yield norm

    def _walk_for_events(self, node, depth: int = 0):
        """Recursively scan the JSON tree for event-like dicts."""
        if depth > 12:
            return
        if isinstance(node, dict):
            # An event-shaped dict has these signals
            if self._looks_like_event(node):
                yield node
            for v in node.values():
                yield from self._walk_for_events(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                yield from self._walk_for_events(v, depth + 1)

    @staticmethod
    def _looks_like_event(d: dict) -> bool:
        keys = set(d.keys())
        has_name = "name" in keys or "title" in keys
        has_url = "url" in keys or "slug" in keys or "event_url" in keys
        has_time = any(k in keys for k in ("start_date", "startDate", "starts_at", "min_show_start_time"))
        return has_name and (has_url or has_time)

    def _normalize(self, ev: dict, city: str) -> dict | None:
        slug = ev.get("slug") or ev.get("url") or ""
        if slug and not slug.startswith("http"):
            url = f"{self.base}/{slug.lstrip('/')}"
        else:
            url = slug
        if not url:
            return None

        title = ev.get("name") or ev.get("title")
        if not title:
            return None

        # Pricing varies — Insider commonly uses min_price or price_range
        price_min = ev.get("min_price") or ev.get("price_min")
        price_max = ev.get("max_price") or ev.get("price_max")
        try:
            price_min = float(price_min) if price_min not in (None, "") else None
        except (TypeError, ValueError):
            price_min = None
        try:
            price_max = float(price_max) if price_max not in (None, "") else None
        except (TypeError, ValueError):
            price_max = None
        is_free = 1 if price_min == 0 else 0

        venue = ev.get("venue") or ev.get("venue_name") or ""
        if isinstance(venue, dict):
            venue = venue.get("name", "")

        starts_at = (
            ev.get("min_show_start_time")
            or ev.get("start_date")
            or ev.get("startDate")
            or ev.get("starts_at")
        )

        image = ev.get("horizontal_cover_image") or ev.get("vertical_cover_image") or ev.get("image")
        if isinstance(image, dict):
            image = image.get("url")

        return {
            "id": self.make_id(self.name, url),
            "source": self.name,
            "source_url": url,
            "title": title.strip(),
            "description": (ev.get("description") or ev.get("short_description") or "").strip()[:2000],
            "city": city,
            "venue": venue,
            "starts_at": starts_at,
            "price_min": price_min,
            "price_max": price_max,
            "currency": "INR",
            "is_free": is_free,
            "image_url": image,
            "raw": ev,
        }
