"""
The 'agent' brain.

What makes this agentic (vs. a plain scraper):
  1. It decides which scrapers to run per city.
  2. For each scraped event, a single Claude call (batched) returns:
       - category (one of the normalized buckets)
       - hotness_score (0-100): an estimate of hype/draw
       - personalities (list[str]): notable names extracted from
         the title / description / venue / organizer
  3. It enriches Lu.ma events with their real `guest_count` from each
     event's detail page (the only source we have that exposes RSVPs).
  4. It batches Claude calls (20 events per request) for cost + latency.
"""
from __future__ import annotations
import asyncio
import json
import logging
import os
import re
from datetime import datetime
from typing import Iterable

import httpx
from anthropic import Anthropic

import db
import agent_tools
from scrapers import SCRAPERS
from scrapers.base import DEFAULT_HEADERS

log = logging.getLogger(__name__)


class _Chat402(Exception):
    """OpenRouter returned HTTP 402 — credit exhausted."""


CATEGORIES = [
    "party", "rave", "networking", "startup", "fitness", "music",
    "comedy", "workshop", "conference", "meetup", "art", "sports", "misc",
]

BATCH_SIZE = 20

ENRICH_SYSTEM_PROMPT = f"""You enrich social event listings with three signals:

1) category — exactly one of:
   {", ".join(CATEGORIES)}

   - party: nightlife, club nights, DJ sets at clubs/bars (NOT raves)
   - rave: underground/techno parties, often warehouses or outdoors
   - networking: networking mixers, founder dinners, pro connect events
   - startup: pitch days, demo days, hackathons, founder talks, VC events
   - fitness: runs, yoga, hikes, gym classes, sports gatherings, wellness
   - music: concerts, gigs, live performances (not club nights)
   - comedy: standup, improv, open mics
   - workshop: hands-on learning, classes, training
   - conference: multi-day or multi-track professional events
   - meetup: casual community gatherings, language exchanges, book clubs
   - art: exhibitions, gallery openings, film screenings, theatre
   - sports: organized sports games and tournaments
   - misc: anything that doesn't fit above

2) hotness — integer 0..100 estimating how "hot" / in-demand the event is.

   Use these signals (in order of weight):
   - Notable names: famous comedians, musicians, founders, celebrities → +30..+50
   - Prestige venue: NMACC, Phoenix Marketcity, Jio World, KCC → +10..+20
   - Scale words: "festival", "fest", "tour", "concert", "convention" → +5..+15
   - Multi-source corroboration (same event seen on multiple platforms) → +5
   - Mass-appeal categories (music, comedy, festival, rave) → +5
   - Free admission with clear public draw → +3
   - Generic workshop / promotional / vendor pages (e.g. "list your event",
     "manage events", boilerplate marathon SEO) → cap at 15
   - Bland title + bland venue + no signals → 5..25 (low background)

   If nothing stands out, default to 30. Reserve 80+ for events that are
   obviously high-profile (e.g. headline comedians, marquee artists, major
   festivals at flagship venues).

3) personalities — array of human names mentioned as performers / hosts /
   featured speakers. Strip prefixes ("Mr.", "DJ", "Live"). Empty array if
   none. Do NOT include venue names, organization names, or generic words.

Reply with ONLY a JSON array, one object per input event in the same order:
[
  {{"id": "<input id>", "category": "<bucket>", "hotness": 42,
    "personalities": ["Biswa Kalyan Rath"],
    "reason": "<10-word phrase explaining the score>"}}
]
No prose, no markdown fences."""


class Agent:
    """The agent supports two providers, picked from the API key prefix:

    - sk-ant-*  → Anthropic native (messages API)
    - sk-or-*   → OpenRouter (OpenAI-compatible chat completions)

    Same Haiku model under the hood; only the wire protocol differs.
    """

    def __init__(self, cities: list[str], model: str | None = None):
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY not set. Copy .env.example to .env and fill it in."
            )
        self.api_key = api_key
        env_model = os.environ.get("CLAUDE_MODEL")
        if api_key.startswith("sk-or-"):
            self.provider = "openrouter"
            default_model = "anthropic/claude-haiku-4.5"
            # An Anthropic-format name (e.g. "claude-haiku-4-5-20251001") won't
            # be recognized by OpenRouter; ignore it in that case.
            if env_model and "/" not in env_model:
                env_model = None
        else:
            self.provider = "anthropic"
            self.client = Anthropic(api_key=api_key)
            default_model = "claude-haiku-4-5-20251001"
        self.model = model or env_model or default_model
        self.cities = cities

    # ── SCRAPING ────────────────────────────────────────────────────────

    async def scrape_all(self) -> dict:
        """Run every scraper across every city, store raw events."""
        new_count = 0
        total = 0
        for ScraperCls in SCRAPERS:
            scraper = ScraperCls()
            try:
                for city in self.cities:
                    async for event in scraper.scrape_city(city):
                        total += 1
                        if db.upsert_event(event):
                            new_count += 1
            finally:
                await scraper.close()
        log.info("scrape complete: %d total, %d new", total, new_count)
        return {"total_seen": total, "new": new_count}

    # ── LU.MA RSVP ENRICHMENT ───────────────────────────────────────────

    async def enrich_luma_attendees(self) -> int:
        """Fetch each Lu.ma event's detail page and extract real RSVP count.

        Updates the `attendees` column in place. Returns count enriched.
        Skips events that already have an attendee count (re-runs are cheap).
        """
        conn = db.get_conn()
        try:
            rows = conn.execute(
                "SELECT id, source_url FROM events "
                "WHERE source = 'luma' AND (attendees IS NULL) "
                "LIMIT 200"
            ).fetchall()
        finally:
            conn.close()
        if not rows:
            return 0

        log.info("[luma-enrich] fetching %d detail pages", len(rows))
        sem = asyncio.Semaphore(8)
        enriched = 0

        async with httpx.AsyncClient(
            headers=DEFAULT_HEADERS, timeout=20.0, follow_redirects=True
        ) as client:
            async def one(row):
                async with sem:
                    try:
                        r = await client.get(row["source_url"])
                        r.raise_for_status()
                        text = r.text
                    except Exception as e:
                        log.warning("[luma-enrich] %s failed: %s", row["source_url"], e)
                        return None
                m = re.search(r'"guest_count"\s*:\s*(\d+)', text)
                if not m:
                    return None
                return (row["id"], int(m.group(1)))

            results = await asyncio.gather(*(one(r) for r in rows))

        for res in results:
            if res is None:
                continue
            event_id, count = res
            db.update_attendees(event_id, count)
            enriched += 1
        log.info("[luma-enrich] enriched %d / %d", enriched, len(rows))
        return enriched

    # ── CLAUDE: BATCHED CATEGORIZE + HOTNESS + PERSONALITIES ─────────────

    def process_pending(self, batch_size: int = 200) -> int:
        """Run Claude over events that still need category / hotness."""
        pending = db.pending_enrichment(limit=batch_size)
        if not pending:
            return 0
        log.info("processing %d events through Claude (batches of %d)", len(pending), BATCH_SIZE)
        done = 0
        for chunk_start in range(0, len(pending), BATCH_SIZE):
            chunk = pending[chunk_start:chunk_start + BATCH_SIZE]
            results = self._enrich_batch(chunk)
            for ev, res in zip(chunk, results):
                cat = res.get("category", "misc")
                hotness = res.get("hotness")
                personalities = res.get("personalities") or []
                reason = res.get("reason") or ""
                try:
                    db.update_enrichment(
                        ev["id"],
                        category=cat if cat in CATEGORIES else "misc",
                        hotness_score=int(hotness) if hotness is not None else None,
                        personalities=personalities if isinstance(personalities, list) else [],
                        hotness_reason=reason[:200] if isinstance(reason, str) else None,
                    )
                    done += 1
                except Exception as e:
                    log.warning("update failed for %s: %s", ev["id"], e)
        return done

    def _enrich_batch(self, events: list[dict]) -> list[dict]:
        """Send a batch to Claude. Returns one result per input event,
        in input order. Falls back to defaults on parsing failure."""
        payload = []
        for ev in events:
            payload.append({
                "id": ev["id"],
                "title": ev.get("title") or "",
                "venue": ev.get("venue") or "",
                "city": ev.get("city") or "",
                "source": ev.get("source") or "",
                "description": (ev.get("description") or "")[:500],
            })

        user_msg = (
            "Enrich the following events. Return a JSON array of objects, "
            "one per event in the same order, with keys: id, category, "
            "hotness, personalities, reason.\n\n"
            f"{json.dumps(payload, ensure_ascii=False)}"
        )

        try:
            text = self._call_llm(ENRICH_SYSTEM_PROMPT, user_msg, max_tokens=4000)
        except Exception as e:
            log.warning("Claude call failed: %s", e)
            return [self._default_result(ev) for ev in events]

        text = text.replace("```json", "").replace("```", "").strip()
        # Strip anything before the first '[' / after the last ']'
        l = text.find("[")
        r = text.rfind("]")
        if l != -1 and r != -1 and r > l:
            text = text[l:r + 1]

        try:
            data = json.loads(text)
            if not isinstance(data, list):
                raise ValueError("not a list")
        except Exception as e:
            log.warning("batch parse failed: %s; raw: %s", e, text[:200])
            return [self._default_result(ev) for ev in events]

        # Match by id
        by_id = {}
        for item in data:
            if isinstance(item, dict) and item.get("id"):
                by_id[str(item["id"])] = item
        results = []
        for ev in events:
            r = by_id.get(ev["id"]) or self._default_result(ev)
            results.append(r)
        return results

    # ── TOOL-USING CHAT ─────────────────────────────────────────────────

    CHAT_SYSTEM_PROMPT = """You are the After Hours agent — a concierge for Indian social events.

The user is exploring a feed of ~850 deduplicated events scraped from 7 platforms (AllEvents, Lu.ma, Eventbrite, HighApe, BookMyShow, Skillbox, Townscript), covering Chandigarh, Delhi, Gurgaon, Mumbai, Bangalore, Pune, Hyderabad.

You have tools to query the database. Use them aggressively. Default to action — when the user asks anything about events, call a tool first, then summarize. Don't ask clarifying questions you can answer with a tool call.

When the user says "tonight", "tomorrow", "this weekend", etc.: call get_current_date FIRST so you know the actual date, then call search_events with the right date filter logic (note: search_events doesn't filter by date — surface upcoming events from the sort='date' results and pick the right ones in your reply).

When recommending: pick 3-5 events max, explain WHY each is interesting (the hotness signals, who's playing, the venue), and link to the source. Keep it tight and opinionated — you're a friend who knows the scene, not a search engine dumping rows.

Use short markdown. Bullets for lists. Bold the event name. End with the link.

Be honest about gaps: if the user asks for something we don't have, say so. Don't invent events or details. Hotness scores are AI-estimated, attendee counts (when shown) are real for Lu.ma only."""

    def chat(self, messages: list[dict], max_iterations: int = 6) -> dict:
        """Run a tool-using conversation.

        `messages` is the full history in OpenAI format
        (`[{"role": "user", "content": "..."}, ...]`). Returns a dict with the
        final assistant reply, plus a transcript of which tools the agent
        called (for UI transparency).
        """
        # Normalize: ensure assistant tool_call messages from prior turns are
        # passed back as-is (history preservation). We start fresh each call
        # with system prompt + the supplied history.
        convo: list[dict] = [{"role": "system", "content": self.CHAT_SYSTEM_PROMPT}]
        convo.extend(messages)

        tool_trace: list[dict] = []

        for step in range(max_iterations):
            try:
                msg = self._chat_step(convo)
            except _Chat402:
                return {
                    "reply": (
                        "⚠️  Out of API credit (OpenRouter HTTP 402). "
                        "Top up at https://openrouter.ai/credits and try again."
                    ),
                    "tools_used": tool_trace,
                    "error": "no_credit",
                }
            except Exception as e:
                log.exception("chat step failed")
                return {
                    "reply": f"Internal error: {e}",
                    "tools_used": tool_trace,
                    "error": "internal",
                }

            convo.append(msg)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                # Final answer
                return {
                    "reply": msg.get("content") or "",
                    "tools_used": tool_trace,
                }

            # Run each tool call and append its result message
            for tc in tool_calls:
                name = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                log.info("[chat] tool %s args=%s", name, args)
                result_json = agent_tools.run_tool(name, args)
                tool_trace.append({"tool": name, "arguments": args, "result_size": len(result_json)})
                convo.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result_json,
                })

        return {
            "reply": (
                "I hit the tool-call iteration limit before composing a reply. "
                "Try a more specific question."
            ),
            "tools_used": tool_trace,
            "error": "iteration_limit",
        }

    def _chat_step(self, convo: list[dict]) -> dict:
        """Single LLM call with tools. Returns the assistant message (dict)."""
        if self.provider == "anthropic":
            # The Anthropic SDK has its own tool-use format. We don't ship
            # this path right now since the configured key is OpenRouter,
            # but we leave a clear unsupported error so anyone wiring up
            # an sk-ant- key sees what's missing.
            raise NotImplementedError(
                "Tool-using chat for the Anthropic SDK path isn't wired up. "
                "Use an OpenRouter key (sk-or-…) or add Anthropic tool-use "
                "support here."
            )

        with httpx.Client(timeout=60.0) as client:
            r = client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "http://localhost:3000",
                    "X-Title": "After Hours Event Agent",
                },
                json={
                    "model": self.model,
                    "messages": convo,
                    "tools": agent_tools.TOOL_SCHEMAS,
                    "tool_choice": "auto",
                    "max_tokens": 1200,
                },
            )
            if r.status_code == 402:
                raise _Chat402()
            r.raise_for_status()
            data = r.json()
            return data["choices"][0]["message"]

    def _call_llm(self, system: str, user: str, *, max_tokens: int) -> str:
        """Provider-agnostic single LLM call. Returns the assistant text."""
        if self.provider == "anthropic":
            resp = self.client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
            return resp.content[0].text.strip() if resp.content else ""

        # OpenRouter — OpenAI-compatible /chat/completions
        with httpx.Client(timeout=60.0) as client:
            r = client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "http://localhost:3000",
                    "X-Title": "After Hours Event Agent",
                },
                json={
                    "model": self.model,
                    "max_tokens": max_tokens,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
            r.raise_for_status()
            data = r.json()
            return (data["choices"][0]["message"]["content"] or "").strip()

    @staticmethod
    def _default_result(event: dict) -> dict:
        return {
            "id": event.get("id"),
            "category": "misc",
            "hotness": 30,
            "personalities": [],
            "reason": "default — Claude failed",
        }

    # ── ENTRY POINT ─────────────────────────────────────────────────────

    async def run_once(self) -> dict:
        scrape_result = await self.scrape_all()
        luma_enriched = await self.enrich_luma_attendees()
        processed = self.process_pending(batch_size=500)
        return {
            "scrape": scrape_result,
            "luma_attendees_enriched": luma_enriched,
            "processed": processed,
            "stats": db.stats(),
            "completed_at": datetime.utcnow().isoformat(),
        }
