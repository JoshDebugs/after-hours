"""FastAPI app. Serves the local website and exposes /api/* endpoints."""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

import db
from agent import Agent

STATIC_DIR = Path(__file__).parent / "static"

CITIES = [c.strip() for c in os.environ.get(
    "CITIES", "chandigarh,delhi,gurgaon,mumbai,bangalore"
).split(",") if c.strip()]


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="Local Event Agent", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-process refresh job state. Single-job model: only one refresh runs at a time.
_refresh_state: dict[str, Any] = {
    "status": "idle",  # idle | running | done | error
    "started_at": None,
    "finished_at": None,
    "result": None,
    "error": None,
}
_refresh_lock = asyncio.Lock()


async def _run_refresh_job():
    _refresh_state.update(
        status="running",
        started_at=time.time(),
        finished_at=None,
        result=None,
        error=None,
    )
    try:
        agent = Agent(cities=CITIES)
        result = await agent.run_once()
        _refresh_state.update(status="done", result=result, finished_at=time.time())
    except Exception as e:
        logging.exception("refresh job failed")
        _refresh_state.update(status="error", error=str(e), finished_at=time.time())


@app.get("/api/events")
def get_events(
    city: str = Query("all"),
    category: str = Query("all"),
    free_only: bool = Query(False),
    limit: int = Query(200, ge=1, le=1000),
    sort: str = Query("date", pattern="^(date|hot)$"),
    q: str = Query(""),
):
    return {
        "events": db.list_events(
            city, category, free_only, limit, sort=sort, q=q or None
        )
    }


@app.get("/api/stats")
def get_stats():
    return {**db.stats(), "cities": CITIES}


@app.post("/api/refresh")
async def trigger_refresh():
    """Kick off the scrape+categorize pipeline in the background.

    Returns immediately with the current job state. Poll /api/refresh/status
    to see progress and the final result.
    """
    async with _refresh_lock:
        if _refresh_state["status"] == "running":
            return {"status": "running", "message": "already running"}
        asyncio.create_task(_run_refresh_job())
    return {"status": "running", "message": "started"}


@app.get("/api/refresh/status")
def refresh_status():
    return _refresh_state


@app.post("/api/categorize")
def categorize_pending(batch: int = Query(50, ge=1, le=500)):
    agent = Agent(cities=CITIES)
    n = agent.process_pending(batch_size=batch)
    return {"processed": n}


class ChatMessage(BaseModel):
    role: str
    content: str | None = None
    tool_calls: list[dict] | None = None
    tool_call_id: str | None = None


class ChatRequest(BaseModel):
    messages: list[ChatMessage]


@app.post("/api/chat")
def chat(payload: ChatRequest):
    """Tool-using conversation. Send the full message history each turn —
    the agent does not persist state server-side."""
    agent = Agent(cities=CITIES)
    # FastAPI gives us pydantic models; strip Nones for the LLM payload.
    msgs = []
    for m in payload.messages:
        d = {"role": m.role}
        if m.content is not None:
            d["content"] = m.content
        if m.tool_calls is not None:
            d["tool_calls"] = m.tool_calls
        if m.tool_call_id is not None:
            d["tool_call_id"] = m.tool_call_id
        msgs.append(d)
    return agent.chat(msgs)


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=False)
