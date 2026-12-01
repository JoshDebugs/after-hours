"""SQLite storage for scraped events."""
import sqlite3
import json
import re
import hashlib
from pathlib import Path
from datetime import datetime
from typing import Iterable

DB_PATH = Path(__file__).parent / "events.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id              TEXT PRIMARY KEY,
    source          TEXT NOT NULL,
    source_url      TEXT NOT NULL,
    title           TEXT NOT NULL,
    description     TEXT,
    city            TEXT,
    venue           TEXT,
    starts_at       TEXT,
    ends_at         TEXT,
    price_min       REAL,
    price_max       REAL,
    currency        TEXT DEFAULT 'INR',
    is_free         INTEGER DEFAULT 0,
    attendees       INTEGER,
    category        TEXT,
    image_url       TEXT,
    raw_json        TEXT,
    scraped_at      TEXT NOT NULL,
    categorized_at  TEXT,
    dedupe_key      TEXT,
    hotness_score   INTEGER,
    personalities   TEXT,
    hotness_reason  TEXT
);
CREATE INDEX IF NOT EXISTS idx_city        ON events(city);
CREATE INDEX IF NOT EXISTS idx_category    ON events(category);
CREATE INDEX IF NOT EXISTS idx_starts_at   ON events(starts_at);
"""


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        # Lightweight migration: add dedupe_key if upgrading an older DB.
        cols = {r[1] for r in conn.execute("PRAGMA table_info(events)").fetchall()}
        if "dedupe_key" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN dedupe_key TEXT")
        if "hotness_score" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN hotness_score INTEGER")
        if "personalities" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN personalities TEXT")
        if "hotness_reason" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN hotness_reason TEXT")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_dedupe_key ON events(dedupe_key)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_hotness ON events(hotness_score DESC)"
        )


_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")
_WS_RE = re.compile(r"\s+")
# Common low-signal words to drop from titles when fingerprinting
_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "at", "on", "by", "for",
    "with", "from", "vs", "vs.", "edition", "live", "tour", "concert", "show",
    "event", "feat", "feat.", "ft", "ft.", "presents", "presented",
}


def _normalize_title(title: str | None) -> str:
    if not title:
        return ""
    t = title.lower()
    t = _PUNCT_RE.sub(" ", t)
    tokens = [w for w in _WS_RE.split(t) if w and w not in _STOP and len(w) > 1]
    return " ".join(tokens)


def _date_bucket(iso: str | None) -> str:
    """Bucket to YYYY-MM-DD (UTC-naive) so the same event on multiple platforms
    matches even if start times differ by an hour or two."""
    if not iso:
        return ""
    s = iso.strip()
    # Common ISO-like prefixes
    for fmt_len in (10, 19):
        try:
            return datetime.fromisoformat(s[:fmt_len].replace("Z", "")).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s[:10]


def compute_dedupe_key(event: dict) -> str:
    """Stable fingerprint across platforms.

    Identical (normalized title, city, date) → identical key, even if URLs differ.
    """
    nt = _normalize_title(event.get("title"))
    city = (event.get("city") or "").strip().lower()
    day = _date_bucket(event.get("starts_at"))
    raw = f"{nt}|{city}|{day}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def upsert_event(event: dict) -> bool:
    """Insert or update an event. Returns True if newly inserted."""
    init_db()
    event = {**event}
    event.setdefault("scraped_at", datetime.utcnow().isoformat())
    if "raw" in event:
        event["raw_json"] = json.dumps(event.pop("raw"), ensure_ascii=False, default=str)
    event.setdefault("dedupe_key", compute_dedupe_key(event))

    # Columns the scraper can fill (overwritten on re-scrape).
    scraper_cols = [
        "id", "source", "source_url", "title", "description", "city", "venue",
        "starts_at", "ends_at", "price_min", "price_max", "currency", "is_free",
        "image_url", "raw_json", "scraped_at", "dedupe_key",
    ]
    # Columns owned by the agent/enrichment step. Preserved across re-scrapes
    # (NULL coalesce: scraper-side NULL won't blow away a previously set value).
    agent_cols = [
        "attendees", "category", "categorized_at",
        "hotness_score", "personalities", "hotness_reason",
    ]
    all_cols = scraper_cols + agent_cols
    row = {c: event.get(c) for c in all_cols}

    with get_conn() as conn:
        cur = conn.execute("SELECT 1 FROM events WHERE id = ?", (row["id"],))
        existed = cur.fetchone() is not None
        placeholders = ",".join(["?"] * len(all_cols))
        # Scraper cols overwrite; agent cols COALESCE (keep old if new is NULL).
        scraper_updates = ",".join(f"{c}=excluded.{c}" for c in scraper_cols if c != "id")
        agent_updates = ",".join(
            f"{c}=COALESCE(excluded.{c}, events.{c})" for c in agent_cols
        )
        updates = ",".join(filter(None, [scraper_updates, agent_updates]))
        conn.execute(
            f"INSERT INTO events ({','.join(all_cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(id) DO UPDATE SET {updates}",
            tuple(row[c] for c in all_cols),
        )
    return not existed


# Source priority for picking the canonical row of a dedupe group.
# Higher = preferred. AllEvents has the richest JSON-LD descriptions; Lu.ma is
# clean but terse. Adjust if you add platforms with stronger metadata.
_SOURCE_PRIORITY = {"allevents": 40, "eventbrite": 35, "luma": 25, "highape": 20, "insider": 10}


def _pick_canonical(rows: list[dict]) -> dict:
    """From a group of duplicate events, return one canonical row plus a
    merged `sources` list and `source_urls` map. Hotness and attendees are
    rolled up across the group so a richer row inherits signals from siblings.
    """
    def score(r):
        return (
            bool(r.get("description")),
            _SOURCE_PRIORITY.get(r.get("source"), 0),
            r.get("scraped_at") or "",
        )
    rows_sorted = sorted(rows, key=score, reverse=True)
    canonical = dict(rows_sorted[0])
    sources: list[str] = []
    source_urls: dict[str, str] = {}
    seen = set()
    merged_personalities: list[str] = []
    seen_personalities: set[str] = set()
    max_hotness: int | None = None
    max_attendees: int | None = None
    hotness_reason: str | None = canonical.get("hotness_reason")

    for r in rows_sorted:
        s = r.get("source")
        if s and s not in seen:
            sources.append(s)
            seen.add(s)
            source_urls[s] = r.get("source_url")
        h = r.get("hotness_score")
        if h is not None and (max_hotness is None or h > max_hotness):
            max_hotness = h
            hotness_reason = r.get("hotness_reason") or hotness_reason
        a = r.get("attendees")
        if a is not None and (max_attendees is None or a > max_attendees):
            max_attendees = a
        # Personalities stored as JSON array string
        p = r.get("personalities")
        if p:
            try:
                names = json.loads(p) if isinstance(p, str) else p
            except (json.JSONDecodeError, TypeError):
                names = []
            for n in names or []:
                if isinstance(n, str) and n.strip() and n.lower() not in seen_personalities:
                    merged_personalities.append(n.strip())
                    seen_personalities.add(n.lower())

    canonical["sources"] = sources
    canonical["source_urls"] = source_urls
    canonical["hotness_score"] = max_hotness
    canonical["hotness_reason"] = hotness_reason
    canonical["attendees"] = max_attendees
    canonical["personalities"] = merged_personalities
    return canonical


def list_events(
    city: str | None = None,
    category: str | None = None,
    free_only: bool = False,
    limit: int = 200,
    sort: str = "date",
    q: str | None = None,
) -> list[dict]:
    """Return deduplicated events.

    sort:
      - "date": chronological (default; soonest first, NULL dates last)
      - "hot":  highest hotness_score first, then date
    """
    init_db()
    # Pull a bigger window so merging + sorting has good options.
    fetch_limit = max(limit * 4 + 100, 600)

    query = "SELECT * FROM events WHERE 1=1"
    params: list = []
    if city and city != "all":
        query += " AND lower(city) = lower(?)"
        params.append(city)
    if category and category != "all":
        query += " AND category = ?"
        params.append(category)
    if free_only:
        query += " AND is_free = 1"
    if q:
        # Case-insensitive substring match across the user-facing text fields.
        like = f"%{q.strip()}%"
        query += (
            " AND ("
            "  title         LIKE ? COLLATE NOCASE"
            "  OR description LIKE ? COLLATE NOCASE"
            "  OR venue       LIKE ? COLLATE NOCASE"
            "  OR personalities LIKE ? COLLATE NOCASE"
            ")"
        )
        params.extend([like, like, like, like])
    # Hide events that have clearly already happened. Events without any
    # start_at (BMS / Skillbox listing cards) are kept since we have no
    # signal either way.
    query += (
        " AND (starts_at IS NULL OR date(starts_at) >= date('now', '-1 day'))"
    )
    # Pull a date-ordered window; sort=hot reorders in Python.
    query += (
        " ORDER BY CASE WHEN starts_at IS NULL THEN 1 ELSE 0 END,"
        " datetime(starts_at) ASC LIMIT ?"
    )
    params.append(fetch_limit)

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(query, params).fetchall()]

    groups: dict[str, list[dict]] = {}
    order: list[str] = []
    for r in rows:
        key = r.get("dedupe_key") or f"_id:{r['id']}"
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(r)

    merged = [_pick_canonical(groups[k]) for k in order]

    if sort == "hot":
        merged.sort(
            key=lambda e: (
                -(e.get("hotness_score") or -1),
                e.get("starts_at") or "9999",
            )
        )

    return merged[:limit]


def pending_enrichment(limit: int = 50) -> list[dict]:
    """Events that haven't been processed by the agent yet (no category OR
    no hotness score). Ordered to favor recently scraped events."""
    init_db()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM events "
            "WHERE category IS NULL OR categorized_at IS NULL "
            "   OR hotness_score IS NULL "
            "ORDER BY scraped_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


# Back-compat alias for callers that haven't migrated yet.
uncategorized = pending_enrichment


def update_category(event_id: str, category: str) -> None:
    init_db()
    with get_conn() as conn:
        conn.execute(
            "UPDATE events SET category = ?, categorized_at = ? WHERE id = ?",
            (category, datetime.utcnow().isoformat(), event_id),
        )


def update_enrichment(
    event_id: str,
    *,
    category: str | None = None,
    hotness_score: int | None = None,
    personalities: list[str] | None = None,
    hotness_reason: str | None = None,
) -> None:
    """Persist agent-derived fields in one update."""
    init_db()
    fields, values = [], []
    if category is not None:
        fields.append("category = ?")
        values.append(category)
        fields.append("categorized_at = ?")
        values.append(datetime.utcnow().isoformat())
    if hotness_score is not None:
        fields.append("hotness_score = ?")
        values.append(int(hotness_score))
    if personalities is not None:
        fields.append("personalities = ?")
        values.append(json.dumps(personalities, ensure_ascii=False))
    if hotness_reason is not None:
        fields.append("hotness_reason = ?")
        values.append(hotness_reason)
    if not fields:
        return
    values.append(event_id)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE events SET {', '.join(fields)} WHERE id = ?",
            tuple(values),
        )


def update_attendees(event_id: str, attendees: int) -> None:
    init_db()
    with get_conn() as conn:
        conn.execute(
            "UPDATE events SET attendees = ? WHERE id = ?",
            (int(attendees), event_id),
        )


def backfill_dedupe_keys() -> int:
    """Compute dedupe_key for any row that doesn't have one yet. Returns the
    number of rows updated."""
    init_db()
    n = 0
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, title, city, starts_at FROM events WHERE dedupe_key IS NULL OR dedupe_key = ''"
        ).fetchall()
        for r in rows:
            key = compute_dedupe_key(dict(r))
            conn.execute("UPDATE events SET dedupe_key = ? WHERE id = ?", (key, r["id"]))
            n += 1
    return n


def stats() -> dict:
    init_db()
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        by_city = dict(conn.execute(
            "SELECT city, COUNT(*) FROM events GROUP BY city"
        ).fetchall())
        by_cat = dict(conn.execute(
            "SELECT COALESCE(category, 'uncategorized'), COUNT(*) FROM events GROUP BY category"
        ).fetchall())
        by_source = dict(conn.execute(
            "SELECT source, COUNT(*) FROM events GROUP BY source"
        ).fetchall())
        # Count unique dedupe groups for a quick "merged total"
        unique_groups = conn.execute(
            "SELECT COUNT(DISTINCT COALESCE(dedupe_key, id)) FROM events"
        ).fetchone()[0]
        return {
            "total": total,
            "unique_events": unique_groups,
            "by_city": by_city,
            "by_category": by_cat,
            "by_source": by_source,
        }
