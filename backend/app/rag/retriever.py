"""Hybrid retrieval: semantic (embedding cosine) + keyword (BM25-lite),
fused with Reciprocal Rank Fusion. Returns citable chunks.

Portable implementation: ranking runs in Python over candidate rows, which
keeps behavior identical on Postgres and SQLite. On pgvector installs, the
semantic candidate pull can be pushed down with `embedding <=> :q` — noted
in README as a scale-up path.
"""
from __future__ import annotations

import math
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KnowledgeChunk, Memory
from app.rag.embeddings import cosine, embed

_TOKEN_RE = re.compile(r"[a-z0-9]+")
RRF_K = 60


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _keyword_score(query_tokens: list[str], doc_tokens: list[str]) -> float:
    """BM25-flavoured lexical score (idf omitted — corpus is small)."""
    if not doc_tokens:
        return 0.0
    tf: dict[str, int] = {}
    for t in doc_tokens:
        tf[t] = tf.get(t, 0) + 1
    score = 0.0
    for qt in query_tokens:
        f = tf.get(qt, 0)
        if f:
            score += (f * 2.2) / (f + 1.2 * (0.25 + 0.75 * len(doc_tokens) / 200))
    return score


def _rrf(*rankings: list[str]) -> dict[str, float]:
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
    return fused


async def search_knowledge(session: AsyncSession, query: str, source: str = "any",
                           k: int = 4) -> list[dict]:
    stmt = select(KnowledgeChunk)
    if source in ("srd", "lore"):
        stmt = stmt.where(KnowledgeChunk.source == source)
    chunks = list((await session.execute(stmt)).scalars())
    if not chunks:
        return []

    qvec = await embed(query)
    qtok = _tokens(query)

    sem = sorted(chunks, key=lambda c: cosine(qvec, c.embedding), reverse=True)
    kw = sorted(chunks, key=lambda c: _keyword_score(qtok, _tokens(c.text + " " + c.title)),
                reverse=True)
    fused = _rrf([c.id for c in sem[:20]], [c.id for c in kw[:20]])
    by_id = {c.id: c for c in chunks}
    top = sorted(fused, key=fused.get, reverse=True)[:k]
    return [
        {"title": by_id[i].title, "source": by_id[i].source,
         "text": by_id[i].text[:900], "citation": f"per {by_id[i].source.upper()}: {by_id[i].title}"}
        for i in top
    ]


async def search_memories(session: AsyncSession, campaign_id: str, query: str,
                          k: int = 5) -> list[dict]:
    stmt = select(Memory).where(Memory.campaign_id == campaign_id)
    memories = list((await session.execute(stmt)).scalars())
    if not memories:
        return []
    qvec = await embed(query)

    def score(m: Memory) -> float:
        recency = 1.0 / (1.0 + math.log1p(max(memories[-1].turn - m.turn, 0) + 1))
        return cosine(qvec, m.embedding) * 0.6 + m.salience * 0.25 + recency * 0.15

    ranked = sorted(memories, key=score, reverse=True)[:k]
    return [{"turn": m.turn, "text": m.text, "salience": m.salience} for m in ranked]
