"""Long-term memory + context management (Phase 4).

Three layers, cheapest first:
1. Recent events — last N narration/action events, verbatim.
2. Story summary — rolling 'story so far', recompressed by the summarizer
   agent when history grows past a threshold.
3. Vector memories — salient events (choices, reveals, relationship
   shifts) embedded for retrieval when relevant, however old.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Campaign, Event, Memory
from app.rag.embeddings import embed

SALIENT_TOOLS = {"set_flag", "update_quest", "award_xp", "update_relationship",
                 "move_player", "start_combat"}


async def record_event(session: AsyncSession, campaign_id: str, turn: int,
                       kind: str, payload: dict) -> None:
    session.add(Event(campaign_id=campaign_id, turn=turn, kind=kind, payload=payload))


async def remember(session: AsyncSession, campaign_id: str, turn: int, text: str,
                   salience: float = 0.5) -> None:
    session.add(Memory(campaign_id=campaign_id, turn=turn, text=text[:1500],
                       salience=max(0.0, min(1.0, salience)),
                       embedding=await embed(text)))


async def maybe_remember_tool(session: AsyncSession, campaign_id: str, turn: int,
                              tool: str, tool_input: dict, result: dict) -> None:
    """Auto-capture salient state changes as memories."""
    if tool not in SALIENT_TOOLS or not result.get("ok"):
        return
    text = f"[turn {turn}] {tool}: {tool_input} -> " + ", ".join(
        f"{k}={v}" for k, v in result.items() if k not in ("ok",))
    salience = 0.8 if tool in ("set_flag", "update_quest", "update_relationship") else 0.5
    await remember(session, campaign_id, turn, text, salience)


async def recent_events(session: AsyncSession, campaign_id: str, limit: int = 20,
                        kinds: tuple[str, ...] = ("player_action", "narration")) -> list[Event]:
    stmt = (select(Event)
            .where(Event.campaign_id == campaign_id, Event.kind.in_(kinds))
            .order_by(Event.id.desc()).limit(limit))
    return list(reversed(list((await session.execute(stmt)).scalars())))


async def turn_count(session: AsyncSession, campaign_id: str) -> int:
    stmt = select(func.coalesce(func.max(Event.turn), 0)).where(
        Event.campaign_id == campaign_id)
    return int((await session.execute(stmt)).scalar_one())


def build_history_messages(events: list[Event]) -> list[dict]:
    """Convert alternating action/narration events into chat messages."""
    messages: list[dict] = []
    for ev in events:
        if ev.kind == "player_action":
            messages.append({"role": "user", "content": ev.payload.get("text", "")})
        elif ev.kind == "narration":
            text = ev.payload.get("text", "")
            if messages and messages[-1]["role"] == "assistant":
                messages[-1]["content"] += "\n" + text
            else:
                messages.append({"role": "assistant", "content": text})
    # providers require user-first, alternating-ish history
    while messages and messages[0]["role"] == "assistant":
        messages.pop(0)
    return messages


async def needs_summarization(session: AsyncSession, campaign_id: str) -> bool:
    settings = get_settings()
    stmt = select(func.count()).select_from(Event).where(
        Event.campaign_id == campaign_id, Event.kind.in_(("player_action", "narration")))
    n = (await session.execute(stmt)).scalar_one()
    return n > settings.summary_trigger_messages


async def summarize_history(session: AsyncSession, router, campaign: Campaign) -> str:
    """Recompress old history into the campaign's rolling story summary
    using the cheap model. Idempotent-ish; cacheable."""
    events = await recent_events(session, campaign.id, limit=200)
    transcript = "\n".join(
        f"{'PLAYER' if e.kind == 'player_action' else 'DM'}: {e.payload.get('text', '')[:400]}"
        for e in events[:-get_settings().max_history_messages]
    )
    if not transcript.strip():
        return campaign.story_summary
    resp = await router.complete(
        session, campaign.id, role="summarizer",
        system=("You compress RPG session history. Merge the EXISTING SUMMARY and NEW "
                "TRANSCRIPT into one 'story so far' under 400 words. Keep: named NPCs and "
                "their dispositions, promises made, items gained/lost, locations visited, "
                "open threads, and unresolved consequences. Drop flavor."),
        messages=[{"role": "user", "content":
                   f"EXISTING SUMMARY:\n{campaign.story_summary or '(none)'}\n\n"
                   f"NEW TRANSCRIPT:\n{transcript}"}],
        max_tokens=700, temperature=0.2, cacheable=True)
    campaign.story_summary = resp.text.strip()
    return campaign.story_summary
