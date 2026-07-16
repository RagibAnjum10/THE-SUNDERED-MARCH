"""AI Dungeon Master — FastAPI entrypoint."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, game
from app.db.session import create_all
from app.obs.logging import RequestTimingMiddleware, setup_logging
from app.rag.ingest import ingest_corpus


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    await create_all()
    await ingest_corpus()
    yield


app = FastAPI(title="AI Dungeon Master", version="0.1.0", lifespan=lifespan)
app.add_middleware(RequestTimingMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(game.router)


@app.get("/api/health")
async def health():
    return {"ok": True}
