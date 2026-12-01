# After Hours · Local Event Agent

A scrapes-while-you-sleep AI agent that pulls social events (parties, raves, startup events, networking, fitness gatherings, etc.) from public listing sites across Indian cities and serves them on a local website at `http://127.0.0.1:8000`.

## What it does

1. **Scrapers** pull raw event listings from AllEvents.in and Insider.in for the cities you configure.
2. **The agent (Claude)** classifies each event into one of: `party · rave · networking · startup · fitness · music · comedy · workshop · conference · meetup · art · sports · misc`.
3. **FastAPI** serves a local website with filters by city, category, and free-entry-only.

## Project layout

```
event-agent/
├── main.py              FastAPI server + serves the website
├── agent.py             The agent (Claude does the categorization)
├── db.py                SQLite layer
├── run_scraper.py       CLI version (no HTTP needed)
├── requirements.txt
├── .env.example         Copy to .env and add your API key
├── scrapers/
│   ├── base.py          Base class
│   ├── allevents.py     AllEvents.in (uses JSON-LD)
│   └── insider.py       Insider.in (uses __NEXT_DATA__)
└── static/
    ├── index.html
    ├── styles.css
    └── app.js
```

## Setup

```bash
# 1. Create a venv
python3 -m venv venv
source venv/bin/activate           # Windows: venv\Scripts\activate

# 2. Install
pip install -r requirements.txt

# 3. Configure
cp .env.example .env
# then edit .env and paste your ANTHROPIC_API_KEY
# (get one at https://console.anthropic.com/)
```

## Run

**Start the website:**
```bash
python main.py
# open http://127.0.0.1:8000
```

Click **REFRESH FEED** in the top right to trigger the scrape + categorize pipeline.

**Or run scraping from the CLI:**
```bash
python run_scraper.py              # scrape + categorize
python run_scraper.py --scrape     # scrape only
python run_scraper.py --cat        # categorize only
python run_scraper.py --stats      # stats
```

**Schedule it (optional):** add to crontab to refresh every 6 hours:
```cron
0 */6 * * * cd /path/to/event-agent && /path/to/venv/bin/python run_scraper.py
```

## Configuration

`.env`:
- `ANTHROPIC_API_KEY` — required
- `CITIES` — comma-separated, e.g. `chandigarh,delhi,gurgaon,mumbai,bangalore,pune,hyderabad`
- `CLAUDE_MODEL` — defaults to `claude-haiku-4-5-20251001` (cheap & fast for classification)

## Things to know

- **Attendee counts** — most ticketing platforms (Insider.in, BookMyShow, Townscript) don't expose how many people RSVP'd. The card shows "— ATTENDEES UNKNOWN" when no count is available. To get attendee counts, add a Meetup.com or Lu.ma scraper — both expose RSVPs publicly.
- **Site changes** — scrapers will break occasionally when sites change their HTML/JSON shape. Each scraper is self-contained in `scrapers/*.py` — fix or replace independently.
- **Anti-bot** — the included scrapers use plain HTTP and respect normal request patterns. If you hit Cloudflare or similar, swap to Playwright (add `playwright` to requirements, then in the scraper use `playwright.async_api`).
- **Rate limiting** — be polite. The default request rate is ~1 city per source per refresh, which is light. Don't loop this every 30 seconds.
- **Terms of Service** — public listings are generally indexable, but each platform has its own ToS. This is built for personal use. If you redistribute, check each source's terms.

## Extending

### Add a new scraper

Create `scrapers/mysite.py`:

```python
from .base import BaseScraper

class MySiteScraper(BaseScraper):
    name = "mysite"

    async def scrape_city(self, city):
        resp = await self.get(f"https://example.com/{city}")
        if not resp: return
        # parse, then yield dicts:
        yield {
            "id": self.make_id(self.name, event_url),
            "source": self.name,
            "source_url": event_url,
            "title": "…",
            "city": city,
            "starts_at": "2026-05-20T20:00:00",
            "price_min": 499,
            "venue": "…",
            "image_url": "…",
            "raw": original_data,
        }
```

Then register it in `scrapers/__init__.py`:

```python
from .mysite import MySiteScraper
SCRAPERS = [AllEventsScraper, InsiderScraper, MySiteScraper]
```

### Good sources to add

| Source | Good for | Difficulty |
|---|---|---|
| **Lu.ma** | startup / founder events, public RSVPs | easy (JSON API in HTML) |
| **Meetup.com** | networking, tech meetups, RSVPs visible | medium (needs API key for full data) |
| **Townscript** | indie events, parties, workshops | easy |
| **District by Zomato** | nightlife, comedy, gigs | medium |
| **BookMyShow Events** | concerts, comedy, conferences | medium |
| **Skillbox** | workshops, classes | easy |

### Improve the agent

Right now the agent classifies one event per call. You can make it smarter by editing `agent.py`:
- Batch 20 events in a single Claude call (much cheaper, faster)
- Have it extract structured fields from messy descriptions (capacity, dress code, age limit)
- Have it deduplicate cross-platform listings (same event on Insider + AllEvents)
- Add a planning step: "given my preferences, which 5 events should I go to this weekend?"

## API

| Endpoint | Method | What |
|---|---|---|
| `/api/events?city=delhi&category=rave&free_only=true` | GET | List events |
| `/api/stats` | GET | Totals by city/category |
| `/api/refresh` | POST | Run full scrape + categorize |
| `/api/categorize?batch=50` | POST | Only categorize pending events |

## License & ethics

For personal use. Don't hammer source sites, don't strip their attribution, and link back to the original listing (the **VIEW & BOOK** link does this).
