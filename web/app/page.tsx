"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChatLauncher, ChatPanel } from "./chat";

type EventItem = {
  id: string;
  source: string;
  source_url: string;
  sources?: string[];
  source_urls?: Record<string, string>;
  title: string | null;
  description?: string | null;
  city: string | null;
  venue?: string | null;
  starts_at?: string | null;
  category?: string | null;
  is_free?: boolean | null;
  price_min?: number | null;
  price_max?: number | null;
  currency?: string | null;
  attendees?: number | null;
  image_url?: string | null;
  hotness_score?: number | null;
  hotness_reason?: string | null;
  personalities?: string[];
};

type Stats = {
  total: number;
  unique_events: number;
  cities: string[];
  by_source?: Record<string, number>;
};

type RefreshState = {
  status: "idle" | "running" | "done" | "error";
  started_at: number | null;
  finished_at: number | null;
  result: { scrape?: { new?: number }; processed?: number; luma_attendees_enriched?: number } | null;
  error: string | null;
};

const CATEGORIES = [
  "all", "party", "rave", "networking", "startup", "fitness",
  "music", "comedy", "workshop", "conference", "meetup", "art",
  "sports", "misc",
];

function decodeEntities(s: string | null | undefined): string {
  if (!s) return "";
  return s
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&apos;/g, "'")
    .replace(/&nbsp;/g, " ")
    .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(parseInt(n, 10)));
}

function fmtDate(iso?: string | null) {
  if (!iso) return null;
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-IN", {
    weekday: "short", day: "2-digit", month: "short",
    hour: "2-digit", minute: "2-digit",
  });
}

function fmtNumber(n: number) {
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10_000 ? 0 : 1)}k`;
  return String(n);
}

function Price({ ev }: { ev: EventItem }) {
  if (ev.is_free) return <span className="price free">FREE</span>;
  const { price_min: min, price_max: max } = ev;
  if (min == null && max == null) {
    return (
      <span className="price unknown" title="Price not exposed on listing page — see source">
        <span className="cur">₹</span>TBA
      </span>
    );
  }
  if (min != null && max != null && max > min) {
    return (
      <span className="price">
        <span className="cur">₹</span>
        {Math.round(min)}–{Math.round(max)}
      </span>
    );
  }
  const v = (min ?? max) as number;
  if (v === 0) return <span className="price free">FREE</span>;
  return (
    <span className="price">
      <span className="cur">₹</span>
      {Math.round(v)}
    </span>
  );
}

function HotBadge({ score }: { score: number }) {
  let tier: "fire" | "hot" | "warm" = "warm";
  if (score >= 70) tier = "fire";
  else if (score >= 50) tier = "hot";
  return (
    <span className={`hot-badge hot-${tier}`}>
      <span className="hot-dot" />
      {tier === "fire" ? "ON FIRE" : tier === "hot" ? "HOT" : "RISING"}
      <span className="hot-score">{score}</span>
    </span>
  );
}

function Card({ ev }: { ev: EventItem }) {
  const cat = (ev.category || "misc").toUpperCase();
  const title = decodeEntities(ev.title) || "Untitled";
  const venue = decodeEntities(ev.venue);
  const sources = ev.sources && ev.sources.length > 0 ? ev.sources : [ev.source];
  const when = fmtDate(ev.starts_at);
  const hot = ev.hotness_score;
  const showHot = hot != null && hot >= 40;
  const ppl = ev.personalities || [];
  const attendees = ev.attendees;

  return (
    <article className="card" data-hot={showHot ? "true" : "false"}>
      {showHot && <HotBadge score={hot!} />}

      <div className="card-tag">
        <span>{cat}</span>
        <span className="source">{sources.join(" · ")}</span>
      </div>

      <h2>
        <a href={ev.source_url} target="_blank" rel="noopener noreferrer">
          {title}
        </a>
      </h2>

      {ppl.length > 0 && (
        <div className="personalities">
          {ppl.slice(0, 4).map((p) => (
            <span key={p} className="person">{decodeEntities(p)}</span>
          ))}
          {ppl.length > 4 && <span className="person more">+{ppl.length - 4}</span>}
        </div>
      )}

      <div className="card-meta">
        <span className="label">When</span>
        <span className="val">{when || "—"}</span>
        <span className="label">Where</span>
        <span className="val">
          {(venue || "—")}{ev.city ? `, ${ev.city}` : ""}
        </span>
      </div>

      <div className="card-footer">
        <div><Price ev={ev} /></div>
        <div className="card-footer-right">
          {attendees != null ? (
            <span className="attendees real" title="Real RSVP count from source">
              <b>{fmtNumber(attendees)}</b> GOING
            </span>
          ) : (
            <span className="attendees" style={{ opacity: 0.4 }}>— RSVPs not exposed</span>
          )}
          <a className="book-link" href={ev.source_url} target="_blank" rel="noopener noreferrer">
            VIEW &amp; BOOK →
          </a>
        </div>
      </div>

    </article>
  );
}

export default function Home() {
  const [city, setCity] = useState("all");
  const [category, setCategory] = useState("all");
  const [freeOnly, setFreeOnly] = useState(false);
  const [sort, setSort] = useState<"hot" | "date">("hot");
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [events, setEvents] = useState<EventItem[]>([]);
  const [stats, setStats] = useState<Stats>({ total: 0, unique_events: 0, cities: [] });
  const [loading, setLoading] = useState(false);
  const [refreshStatus, setRefreshStatus] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [chatOpen, setChatOpen] = useState(false);
  const pollRef = useRef<number | null>(null);

  // Debounce the search input so we don't fetch on every keystroke.
  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedQuery(query.trim()), 220);
    return () => window.clearTimeout(t);
  }, [query]);

  const todayLabel = useMemo(
    () =>
      new Date()
        .toLocaleDateString("en-IN", {
          weekday: "short", day: "2-digit", month: "short", year: "numeric",
        })
        .toUpperCase(),
    [],
  );

  const loadEvents = useCallback(async () => {
    setLoading(true);
    const params = new URLSearchParams({
      city, category, free_only: String(freeOnly), limit: "300", sort,
    });
    if (debouncedQuery) params.set("q", debouncedQuery);
    try {
      const r = await fetch(`/api/events?${params}`);
      const data: { events: EventItem[] } = await r.json();
      setEvents(data.events ?? []);
    } finally {
      setLoading(false);
    }
  }, [city, category, freeOnly, sort, debouncedQuery]);

  const loadStats = useCallback(async () => {
    const r = await fetch("/api/stats");
    const data: Stats = await r.json();
    setStats(data);
  }, []);

  useEffect(() => { loadStats(); }, [loadStats]);
  useEffect(() => { loadEvents(); }, [loadEvents]);

  const stopPolling = () => {
    if (pollRef.current != null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  const startPolling = useCallback(() => {
    stopPolling();
    pollRef.current = window.setInterval(async () => {
      try {
        const r = await fetch("/api/refresh/status");
        const s: RefreshState = await r.json();
        if (s.status === "done") {
          stopPolling();
          setRefreshing(false);
          const newN = s.result?.scrape?.new ?? 0;
          const proc = s.result?.processed ?? 0;
          const rsvp = s.result?.luma_attendees_enriched ?? 0;
          setRefreshStatus(`+${newN} NEW · ${proc} SCORED · ${rsvp} RSVPS`);
          await loadStats();
          await loadEvents();
          window.setTimeout(() => setRefreshStatus(""), 10000);
        } else if (s.status === "error") {
          stopPolling();
          setRefreshing(false);
          setRefreshStatus("ERROR · CHECK CONSOLE");
          console.error("refresh failed:", s.error);
        }
      } catch (e) {
        console.error(e);
      }
    }, 2000);
  }, [loadEvents, loadStats]);

  useEffect(() => {
    (async () => {
      try {
        const r = await fetch("/api/refresh/status");
        const s: RefreshState = await r.json();
        if (s.status === "running") {
          setRefreshing(true);
          setRefreshStatus("AGENT WORKING…");
          startPolling();
        }
      } catch {}
    })();
    return () => stopPolling();
  }, [startPolling]);

  const onRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    setRefreshStatus("AGENT WORKING…");
    try {
      const r = await fetch("/api/refresh", { method: "POST" });
      if (!r.ok) throw new Error(await r.text());
      startPolling();
    } catch (e) {
      console.error(e);
      setRefreshing(false);
      setRefreshStatus("ERROR · CHECK CONSOLE");
    }
  };

  const cityChips = ["all", ...(stats.cities || [])];
  const sourceTotal = Object.values(stats.by_source || {}).reduce((a, b) => a + b, 0);

  return (
    <>
      <header className="masthead">
        <div className="brand">
          <div className="logo-stack">
            <span className="ed">EDITION</span>
            <span className="num">{todayLabel}</span>
            <span className="dim">·</span>
            <span className="dim">{sourceTotal > 0 ? `${Object.keys(stats.by_source || {}).length} SOURCES` : ""}</span>
          </div>
          <h1>
            After<span className="dot">·</span>Hours
          </h1>
          <p className="tagline">
            A local agent scraping social life across Indian cities. Sorted by
            heat — celebrities, sold-out signals, festival scale. Hover any
            card for context.
          </p>
        </div>
        <div className="meta-col">
          <div className="stat-block">
            <div className="stat">
              <span>{stats.unique_events ?? stats.total ?? 0}</span>
              <label>EVENTS</label>
            </div>
            <div className="stat">
              <span>{(stats.cities || []).length}</span>
              <label>CITIES</label>
            </div>
          </div>
          <button
            className="refresh"
            disabled={refreshing}
            onClick={onRefresh}
          >
            <span className="dot-blink" />
            <span className="refresh-label">
              {refreshing ? "WORKING…" : "REFRESH FEED"}
            </span>
          </button>
          <div className="status">{refreshStatus}</div>
        </div>
      </header>

      <nav className="filters">
        <div className="search-wrap">
          <span className="search-icon" aria-hidden>⌕</span>
          <input
            type="search"
            className="search"
            placeholder="Search by event, artist, venue…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            spellCheck={false}
          />
          {query && (
            <button
              type="button"
              className="search-clear"
              onClick={() => setQuery("")}
              aria-label="Clear search"
            >
              ×
            </button>
          )}
        </div>
        <div className="filter-group">
          <label>CITY</label>
          <div className="chips">
            {cityChips.map((c) => (
              <button
                key={c}
                className={`chip${c === city ? " active" : ""}`}
                onClick={() => setCity(c)}
              >
                {c}
              </button>
            ))}
          </div>
        </div>
        <div className="filter-group">
          <label>CATEGORY</label>
          <div className="chips">
            {CATEGORIES.map((c) => (
              <button
                key={c}
                className={`chip${c === category ? " active" : ""}`}
                onClick={() => setCategory(c)}
              >
                {c}
              </button>
            ))}
          </div>
        </div>
        <div className="filter-controls">
          <div className="sort-toggle">
            <button
              className={`chip sort${sort === "hot" ? " active" : ""}`}
              onClick={() => setSort("hot")}
              title="Sort by hotness score"
            >
              🔥 hot
            </button>
            <button
              className={`chip sort${sort === "date" ? " active" : ""}`}
              onClick={() => setSort("date")}
              title="Sort by date"
            >
              date
            </button>
          </div>
          <label className="toggle">
            <input
              type="checkbox"
              checked={freeOnly}
              onChange={(e) => setFreeOnly(e.target.checked)}
            />
            <span>FREE ENTRY</span>
          </label>
        </div>
      </nav>

      <main className="grid">
        {loading && events.length === 0 ? (
          <div className="empty">
            <h3>Loading…</h3>
          </div>
        ) : events.length === 0 ? (
          <div className="empty">
            <h3>Nothing matches.</h3>
            <p>
              {debouncedQuery
                ? `No events match "${debouncedQuery}". Try a shorter or different term.`
                : "Try a different city or category, or hit refresh feed."}
            </p>
          </div>
        ) : (
          events.map((ev) => <Card key={ev.id} ev={ev} />)
        )}
      </main>

      <footer className="foot">
        <span>
          locally hosted · {sourceTotal > 0 ? `${sourceTotal} listings across ${Object.keys(stats.by_source || {}).length} sources` : "—"}
        </span>
        <span className="dim">heat scores are AI-estimated · attendee counts where exposed (lu.ma only)</span>
      </footer>

      <ChatLauncher onClick={() => setChatOpen(true)} />
      <ChatPanel open={chatOpen} onClose={() => setChatOpen(false)} />
    </>
  );
}
