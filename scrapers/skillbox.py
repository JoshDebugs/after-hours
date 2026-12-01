"""
Skillbox scraper (Playwright-based).

Skillbox is a React SPA so we need a real browser to render the city pages.
Each `/events-{city}` page surfaces ~12 events as `<a href="/events/{slug}">`
anchors with the title as the anchor text and an `<img>` child for the cover.

Description, date and price are not exposed on the listing page; the agent
will categorize from the title.
"""
from __future__ import annotations
import logging
import re
from typing import AsyncIterator

from bs4 import BeautifulSoup

from .playwright_base import PlaywrightBaseScraper

log = logging.getLogger(__name__)

CITY_SLUGS = {
    "chandigarh": "chandigarh",
    "delhi": "new-delhi",
    "gurgaon": "gurgaon",
    "noida": "delhi",
    "mumbai": "mumbai",
    "bangalore": "bangalore",
    "bengaluru": "bangalore",
    "pune": "pune",
    "hyderabad": "hyderabad",
    "goa": "goa",
}

_HREF_RE = re.compile(r"^/events/[a-z0-9-]+$")


class SkillboxScraper(PlaywrightBaseScraper):
    name = "skillbox"
    base = "https://skillboxes.com"

    # SPA but no Cloudflare — reuse the browser context.
    fresh_context_per_city = False
    scroll_px = 3500
    post_scroll_wait_s = 2.0

    def url_for_city(self, city: str) -> str:
        slug = CITY_SLUGS.get(city.lower(), city.lower())
        return f"{self.base}/events-{slug}"

    async def parse(self, html: str, city: str) -> list[dict]:
        soup = BeautifulSoup(html, "lxml")
        seen: set[str] = set()
        out: list[dict] = []
        for a in soup.find_all("a", href=_HREF_RE):
            href = a.get("href")
            if href in seen:
                continue
            title = a.get_text(separator=" ", strip=True)
            if not title or len(title) < 4:
                continue
            seen.add(href)
            img = a.find("img")
            img_src = img.get("src") if img else None
            url = f"{self.base}{href}"
            out.append({
                "id": self.make_id(self.name, url),
                "source": self.name,
                "source_url": url,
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
                "image_url": img_src,
                "raw": {"href": href, "title": title},
            })
        return out
