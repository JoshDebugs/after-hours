"""Tools the chat agent can call.

Each tool is a plain Python function returning JSON-serializable data. The
schema (`TOOL_SCHEMAS`) is what we send to the LLM so it knows how to call
them. The dispatcher (`run_tool`) maps a tool name + arguments to the function
and serializes the result for the LLM.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import db

# How much of each event row do we hand back to the LLM. Trim to keep
# token usage bounded; the LLM can always re-query for details.
_LIST_FIELDS = (
    "id", "title", "city", "venue", "category",
    "starts_at", "is_free", "price_min", "price_max", "currency",
    "hotness_score", "personalities", "sources", "source_url",
    "attendees",
)

_DETAIL_FIELDS = _LIST_FIELDS + (
    "description", "hotness_reason", "image_url", "source_urls",
    "ends_at",
)


def _trim_event(ev: dict, fields: tuple[str, ...]) -> dict:
    out: dict[str, Any] = {}
    for f in fields:
        v = ev.get(f)
        if v is None:
            continue
        # Truncate long strings; LLM doesn't need the full description blob
        if isinstance(v, str) and len(v) > 600:
            v = v[:600] + "…"
        out[f] = v
    return out


# ── tool implementations ────────────────────────────────────────────────────


def search_events(
    q: str | None = None,
    city: str | None = None,
    category: str | None = None,
    free_only: bool = False,
    sort: str = "hot",
    limit: int = 10,
) -> dict:
    """Search the event database. Returns up to `limit` events."""
    events = db.list_events(
        city=city,
        category=category,
        free_only=bool(free_only),
        limit=min(max(int(limit), 1), 50),
        sort=sort if sort in ("hot", "date") else "hot",
        q=q or None,
    )
    return {
        "count": len(events),
        "events": [_trim_event(e, _LIST_FIELDS) for e in events],
    }


def get_event_details(event_id: str) -> dict:
    """Return everything we know about one event by id."""
    init = db.init_db
    init()
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return {"error": f"no event with id {event_id!r}"}
    ev = dict(row)
    # Re-run canonical merge so we surface multi-source data
    full = db.list_events(limit=1, q=ev.get("title")[:30] if ev.get("title") else None)
    matched = next((e for e in full if e.get("id") == event_id), None)
    if matched:
        ev.update({
            "sources": matched.get("sources"),
            "source_urls": matched.get("source_urls"),
            "attendees": matched.get("attendees"),
            "personalities": matched.get("personalities"),
        })
    # Parse personalities JSON
    if isinstance(ev.get("personalities"), str):
        try:
            ev["personalities"] = json.loads(ev["personalities"])
        except json.JSONDecodeError:
            ev["personalities"] = []
    return _trim_event(ev, _DETAIL_FIELDS)


def get_stats() -> dict:
    """Return per-city / per-category / per-source counts + global totals."""
    return db.stats()


def find_similar(event_id: str, limit: int = 5) -> dict:
    """Find events similar to a given one: same category, overlapping
    personalities, or shared title tokens. Excludes the input event."""
    conn = db.get_conn()
    try:
        row = conn.execute(
            "SELECT title, category, city, personalities, dedupe_key "
            "FROM events WHERE id = ?",
            (event_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return {"error": f"no event with id {event_id!r}"}

    ref_title = (row["title"] or "").lower()
    ref_cat = row["category"]
    try:
        ref_people = json.loads(row["personalities"] or "[]")
    except json.JSONDecodeError:
        ref_people = []

    # Pull a candidate pool by category, then score by title-token overlap
    # + personality overlap. SQLite has no built-in similarity so we do this
    # in Python over a reasonable sample.
    pool = db.list_events(category=ref_cat, limit=200, sort="hot")
    ref_tokens = {t for t in ref_title.split() if len(t) > 3}

    scored: list[tuple[float, dict]] = []
    for ev in pool:
        if ev.get("id") == event_id:
            continue
        if ev.get("dedupe_key") == row["dedupe_key"]:
            continue  # cross-source duplicate, not "similar"
        title_tokens = {t for t in (ev.get("title") or "").lower().split() if len(t) > 3}
        title_overlap = len(ref_tokens & title_tokens)
        ppl_overlap = len(set(ev.get("personalities") or []) & set(ref_people))
        score = ppl_overlap * 10 + title_overlap * 2 + (ev.get("hotness_score") or 0) * 0.05
        if score > 0 or ppl_overlap > 0:
            scored.append((score, ev))
    scored.sort(key=lambda x: x[0], reverse=True)
    top = [_trim_event(e, _LIST_FIELDS) for _, e in scored[:limit]]
    return {"count": len(top), "events": top}


def get_current_date() -> dict:
    """Return today's date so the agent can reason about 'tomorrow',
    'this weekend', etc."""
    now = datetime.now()
    weekday = now.strftime("%A")
    return {
        "today": now.strftime("%Y-%m-%d"),
        "weekday": weekday,
        "iso": now.isoformat(),
    }


# ── schemas (sent to the LLM) ───────────────────────────────────────────────


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_events",
            "description": (
                "Search the local event database. Use this whenever the user "
                "asks 'what's happening', 'find me X', 'show events in Y'. "
                "Returns deduplicated events from 7 sources (AllEvents, Lu.ma, "
                "Eventbrite, HighApe, BookMyShow, Skillbox, Townscript) with "
                "an AI-estimated hotness score."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "q": {
                        "type": "string",
                        "description": (
                            "Free-text query — matches title, description, "
                            "venue, personalities. Use single keywords for "
                            "broader matches."
                        ),
                    },
                    "city": {
                        "type": "string",
                        "description": (
                            "One of: chandigarh, delhi, gurgaon, mumbai, "
                            "bangalore, pune, hyderabad. Omit for all cities."
                        ),
                    },
                    "category": {
                        "type": "string",
                        "enum": [
                            "party", "rave", "networking", "startup", "fitness",
                            "music", "comedy", "workshop", "conference",
                            "meetup", "art", "sports", "misc",
                        ],
                    },
                    "free_only": {"type": "boolean", "default": False},
                    "sort": {
                        "type": "string",
                        "enum": ["hot", "date"],
                        "default": "hot",
                        "description": "'hot' ranks by AI-estimated hotness; 'date' by chronological order.",
                    },
                    "limit": {
                        "type": "integer",
                        "default": 10,
                        "minimum": 1,
                        "maximum": 50,
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_event_details",
            "description": (
                "Fetch the full record for a single event by id. Use this "
                "after search_events when the user asks about specifics "
                "(description, why it's hot, who's involved)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "event_id": {"type": "string"},
                },
                "required": ["event_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_similar",
            "description": (
                "Find events similar to a given one (same category, shared "
                "personalities, similar titles). Use this when the user says "
                "'more like this' or 'other things by [artist]'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "event_id": {"type": "string"},
                    "limit": {"type": "integer", "default": 5, "maximum": 20},
                },
                "required": ["event_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stats",
            "description": (
                "Per-city, per-category, per-source event counts. Use this "
                "when the user asks 'how many events do we have' or 'what's "
                "the breakdown'."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_date",
            "description": (
                "Return today's date and weekday. Use this any time the user "
                "mentions relative dates ('tonight', 'tomorrow', 'this "
                "weekend', 'next Saturday')."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]


_DISPATCH = {
    "search_events": search_events,
    "get_event_details": get_event_details,
    "find_similar": find_similar,
    "get_stats": get_stats,
    "get_current_date": get_current_date,
}


def run_tool(name: str, arguments: dict) -> str:
    """Dispatch one tool call. Returns a JSON string for the LLM."""
    fn = _DISPATCH.get(name)
    if fn is None:
        return json.dumps({"error": f"unknown tool: {name}"})
    try:
        result = fn(**(arguments or {}))
    except TypeError as e:
        return json.dumps({"error": f"bad arguments for {name}: {e}"})
    except Exception as e:
        return json.dumps({"error": f"{name} failed: {e}"})
    return json.dumps(result, ensure_ascii=False, default=str)
