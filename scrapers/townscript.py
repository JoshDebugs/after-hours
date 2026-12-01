"""
Townscript scraper (Playwright-based).

Townscript is a heavy Angular SPA. Its `/in/{city}` page renders Event JSON-LD
blocks AFTER JS execution. Content is dominated by SEO-friendly virtual
marathons / cyclothons; genuine city-local listings are sparser than other
sources. We add it anyway for completeness; dedup handles any cross-site
overlap.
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
    "delhi": "delhi",
    "gurgaon": "delhi",     # Townscript groups NCR cities under delhi
    "noida": "delhi",
    "mumbai": "mumbai",
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "pune": "pune",
    "hyderabad": "hyderabad",
}


class TownscriptScraper(PlaywrightBaseScraper):
    name = "townscript"
    base = "https://www.townscript.com"

    fresh_context_per_city = False
    wait_for_idle_ms = 12000
    scroll_px = 2500
    post_scroll_wait_s = 2.0

    def url_for_city(self, city: str) -> str:
        slug = CITY_SLUGS.get(city.lower(), city.lower())
        return f"{self.base}/in/{slug}"

    async def parse(self, html: str, city: str) -> list[dict]:
        soup = BeautifulSoup(html, "lxml")
        seen: set[str] = set()
        out: list[dict] = []
        for block in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(block.string or "{}")
            except json.JSONDecodeError:
                continue
            # Townscript writes one Event per <script> block.
            nodes = data if isinstance(data, list) else [data]
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                t = node.get("@type")
                if t != "Event" and (not isinstance(t, list) or "Event" not in t):
                    continue
                norm = self._normalize(node, city)
                if not norm:
                    continue
                if norm["source_url"] in seen:
                    continue
                seen.add(norm["source_url"])
                out.append(norm)
        return out

    def _normalize(self, ev: dict, city: str) -> dict | None:
        url = ev.get("url") or ""
        if not url:
            return None
        # Townscript sometimes outputs //e/... with leading double slash
        url = re.sub(r"^//+", "/", url)
        if not url.startswith("http"):
            url = self.base + url.lstrip("/").replace("https:", "")
        # Re-normalize accidental double slashes after the host
        url = re.sub(r"(?<!:)//+", "/", url)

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
