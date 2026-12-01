"""
AllEvents.in scraper.

Approach: AllEvents.in embeds schema.org Event JSON-LD in its listing pages,
which is far more stable than parsing rendered HTML. We pull those blocks and
follow up with detail pages only when needed.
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
    "mumbai": "mumbai",
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "pune": "pune",
    "hyderabad": "hyderabad",
    "noida": "noida",
}


class AllEventsScraper(BaseScraper):
    name = "allevents"
    base = "https://allevents.in"

    async def scrape_city(self, city: str) -> AsyncIterator[dict]:
        slug = CITY_SLUGS.get(city.lower(), city.lower())
        url = f"{self.base}/{slug}/all"
        log.info("[allevents] scraping %s -> %s", city, url)
        resp = await self.get(url)
        if not resp:
            return

        soup = BeautifulSoup(resp.text, "lxml")

        # Strategy 1: schema.org JSON-LD blocks (preferred)
        for block in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(block.string or "{}")
            except json.JSONDecodeError:
                continue
            for ev in self._extract_events_from_jsonld(data):
                norm = self._normalize(ev, city)
                if norm:
                    yield norm

        # Strategy 2: fallback to anchor tags pointing to event pages
        seen = set()
        for a in soup.select("a[href*='/event-']"):
            href = a.get("href", "")
            if not href.startswith("http"):
                href = self.base + href
            if href in seen:
                continue
            seen.add(href)
            title = a.get_text(strip=True)
            if not title or len(title) < 4:
                continue
            yield {
                "id": self.make_id(self.name, href),
                "source": self.name,
                "source_url": href,
                "title": title,
                "city": city,
                "raw": {"href": href, "anchor_text": title},
            }

    @staticmethod
    def _extract_events_from_jsonld(data) -> list[dict]:
        out = []
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            t = item.get("@type")
            if t == "Event" or (isinstance(t, list) and "Event" in t):
                out.append(item)
            # ItemList of events
            if "itemListElement" in item:
                for el in item["itemListElement"]:
                    el = el.get("item", el) if isinstance(el, dict) else {}
                    if isinstance(el, dict) and el.get("@type") in ("Event", ["Event"]):
                        out.append(el)
        return out

    def _normalize(self, ev: dict, city: str) -> dict | None:
        url = ev.get("url") or ""
        if not url:
            return None
        if not url.startswith("http"):
            url = self.base + url

        offers = ev.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}

        price_min, price_max, is_free, currency = None, None, 0, "INR"
        if isinstance(offers, dict):
            currency = offers.get("priceCurrency", "INR")
            raw_price = offers.get("price")
            if raw_price is not None:
                try:
                    p = float(re.sub(r"[^\d.]", "", str(raw_price)) or 0)
                    price_min = price_max = p
                    is_free = 1 if p == 0 else 0
                except ValueError:
                    pass

        location = ev.get("location") or {}
        if isinstance(location, list):
            location = location[0] if location else {}
        venue = ""
        if isinstance(location, dict):
            venue = location.get("name", "")
            addr = location.get("address")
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
            "title": ev.get("name", "").strip(),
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
