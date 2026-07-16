"""Ingest the RAG corpus (content/srd/*.md + content/lore/*.md).

Chunking: split on `## ` headings — one chunk per rule/lore section, which
keeps citations precise ("per SRD: Grappling").
"""
from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import delete, func, select

from app.db.models import KnowledgeChunk
from app.db.session import session_factory
from app.rag.embeddings import embed

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content"


def chunk_markdown(text: str, default_title: str) -> list[tuple[str, str]]:
    """Return (title, body) chunks split on H2 headings."""
    parts = re.split(r"^## +", text, flags=re.MULTILINE)
    chunks: list[tuple[str, str]] = []
    for part in parts:
        part = part.strip()
        if not part or part.startswith("# "):
            continue
        lines = part.splitlines()
        title = lines[0].strip() if lines else default_title
        body = "\n".join(lines[1:]).strip()
        if body:
            chunks.append((title, body))
    return chunks


async def ingest_corpus(force: bool = False, session=None) -> int:
    if session is not None:
        return await _ingest(session, force)
    async with session_factory()() as own:
        return await _ingest(own, force)


async def _ingest(session, force: bool) -> int:
    count = (await session.execute(
        select(func.count()).select_from(KnowledgeChunk))).scalar_one()
    if count and not force:
        return count
    if force:
        await session.execute(delete(KnowledgeChunk))

    n = 0
    for source in ("srd", "lore"):
        folder = CONTENT_DIR / source
        if not folder.exists():
            continue
        for md in sorted(folder.glob("*.md")):
            for title, body in chunk_markdown(md.read_text(encoding="utf-8"), md.stem):
                text = title + "\n" + body
                session.add(KnowledgeChunk(
                    source=source, title=title, text=body,
                    embedding=await embed(text)))
                n += 1
    await session.commit()
    return n
