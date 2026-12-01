// ───────────────────────────────────────────────────────
// After Hours — local agent frontend
// ───────────────────────────────────────────────────────

const state = {
  city: "all",
  category: "all",
  freeOnly: false,
  cities: [],
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

// ── DATE STRIP ─────────────────────────────────────────
const todayLabel = new Date().toLocaleDateString("en-IN", {
  weekday: "short",
  day: "2-digit",
  month: "short",
  year: "numeric",
}).toUpperCase();
$("#todayDate").textContent = todayLabel;

// ── HELPERS ────────────────────────────────────────────
function fmtPrice(ev) {
  if (ev.is_free) return `<span class="price free">FREE</span>`;
  const min = ev.price_min, max = ev.price_max;
  if (min == null && max == null) {
    return `<span class="price"><span class="cur">${ev.currency || "INR"}</span>—</span>`;
  }
  if (min != null && max != null && max > min) {
    return `<span class="price"><span class="cur">₹</span>${Math.round(min)}–${Math.round(max)}</span>`;
  }
  const v = min ?? max;
  return `<span class="price"><span class="cur">₹</span>${Math.round(v)}</span>`;
}

function fmtDate(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    if (isNaN(d)) return iso;
    return d.toLocaleString("en-IN", {
      weekday: "short", day: "2-digit", month: "short",
      hour: "2-digit", minute: "2-digit",
    });
  } catch { return iso; }
}

function el(html) {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

// ── RENDER ─────────────────────────────────────────────
function renderCard(ev) {
  const cat = (ev.category || "misc").toUpperCase();
  const desc = (ev.description || "").slice(0, 240);
  const attendees = ev.attendees
    ? `<span class="attendees"><b>${ev.attendees}</b> GOING</span>`
    : `<span class="attendees" style="opacity:.4">— ATTENDEES UNKNOWN</span>`;
  return `
    <article class="card">
      <div class="card-tag">
        <span>${cat}</span>
        <span class="source">${ev.source}</span>
      </div>
      <h2><a href="${ev.source_url}" target="_blank" rel="noopener">${escapeHtml(ev.title || "Untitled")}</a></h2>
      <div class="card-meta">
        <span class="label">When</span><span class="val">${fmtDate(ev.starts_at)}</span>
        <span class="label">Where</span><span class="val">${escapeHtml(ev.venue || "—")}, ${escapeHtml(ev.city || "")}</span>
      </div>
      ${desc ? `<p class="card-desc">${escapeHtml(desc)}</p>` : ""}
      <div class="card-footer">
        <div>${fmtPrice(ev)}</div>
        <div style="display:flex;flex-direction:column;align-items:flex-end;gap:6px">
          ${attendees}
          <a class="book-link" href="${ev.source_url}" target="_blank" rel="noopener">VIEW & BOOK →</a>
        </div>
      </div>
    </article>`;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

async function loadEvents() {
  const params = new URLSearchParams({
    city: state.city,
    category: state.category,
    free_only: state.freeOnly,
    limit: "300",
  });
  const r = await fetch("/api/events?" + params);
  const { events } = await r.json();
  const grid = $("#grid");
  if (!events.length) {
    grid.innerHTML = `<div class="empty">
      <h3>Nothing here yet.</h3>
      <p>Hit refresh feed to fetch fresh listings.</p>
    </div>`;
    return;
  }
  grid.innerHTML = events.map(renderCard).join("");
}

async function loadStats() {
  const r = await fetch("/api/stats");
  const s = await r.json();
  $("#statTotal").textContent = s.total ?? 0;
  $("#statCities").textContent = (s.cities || []).length;
  state.cities = s.cities || [];
  renderCityChips();
}

function renderCityChips() {
  const wrap = $("#cityChips");
  const cities = ["all", ...state.cities];
  wrap.innerHTML = cities.map(c =>
    `<button class="chip ${c === state.city ? "active" : ""}" data-city="${c}">${c}</button>`
  ).join("");
  wrap.querySelectorAll(".chip").forEach(b => b.addEventListener("click", () => {
    state.city = b.dataset.city;
    renderCityChips();
    loadEvents();
  }));
}

// ── EVENTS ─────────────────────────────────────────────
$("#catChips").querySelectorAll(".chip").forEach(b => {
  b.addEventListener("click", () => {
    $$("#catChips .chip").forEach(x => x.classList.remove("active"));
    b.classList.add("active");
    state.category = b.dataset.cat;
    loadEvents();
  });
});

$("#freeOnly").addEventListener("change", e => {
  state.freeOnly = e.target.checked;
  loadEvents();
});

$("#refreshBtn").addEventListener("click", async () => {
  const btn = $("#refreshBtn");
  const status = $("#refreshStatus");
  btn.disabled = true;
  status.textContent = "AGENT WORKING…";
  try {
    const r = await fetch("/api/refresh", { method: "POST" });
    if (!r.ok) throw new Error(await r.text());
    const data = await r.json();
    status.textContent = `+${data.scrape.new} NEW · ${data.categorized} CATEGORIZED`;
    await loadStats();
    await loadEvents();
  } catch (e) {
    status.textContent = "ERROR · CHECK CONSOLE";
    console.error(e);
  } finally {
    btn.disabled = false;
    setTimeout(() => (status.textContent = ""), 8000);
  }
});

// ── INIT ───────────────────────────────────────────────
(async () => {
  await loadStats();
  await loadEvents();
})();
