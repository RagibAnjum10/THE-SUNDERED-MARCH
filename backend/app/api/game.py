"""Game routes: campaigns, character creation, state, the SSE play turn,
event log, and the cost meter."""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import StreamingResponse

from app.agents.orchestrator import GameOrchestrator, build_state_block
from app.api.auth import current_user
from app.config import get_settings
from app.content import world
from app.db.models import (
    NPC,
    Campaign,
    Character,
    CostRecord,
    Event,
    InventoryItem,
    Quest,
    User,
)
from app.db.session import get_session, session_factory
from app.engine import character as chargen
from app.llm.provider import make_provider
from app.llm.router import BudgetExceeded, ModelRouter
from app.memory import service as memory

router = APIRouter(prefix="/api", tags=["game"])
log = logging.getLogger("game")

_router_singleton: ModelRouter | None = None


def get_model_router() -> ModelRouter:
    global _router_singleton
    if _router_singleton is None:
        settings = get_settings()
        _router_singleton = ModelRouter(make_provider(settings.llm_provider, settings))
    return _router_singleton


# ------------------------------------------------------------------ campaigns
class CampaignCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


@router.post("/campaigns")
async def create_campaign(body: CampaignCreate, user: User = Depends(current_user),
                          session: AsyncSession = Depends(get_session)):
    campaign = Campaign(user_id=user.id, name=body.name)
    session.add(campaign)
    await session.flush()
    # Seed companions + main quest
    for slug, spec in world.COMPANIONS.items():
        session.add(NPC(campaign_id=campaign.id, slug=slug, name=spec["name"],
                        kind="companion", personality=spec["personality"],
                        secret=spec["secret"], location=spec["location"],
                        stats=spec["stats"], hp=spec["hp"], max_hp=spec["max_hp"]))
    mq = world.MAIN_QUEST
    session.add(Quest(campaign_id=campaign.id, slug=mq["slug"], title=mq["title"],
                      description=mq["description"]))
    await session.commit()
    return {"id": campaign.id, "name": campaign.name}


@router.get("/campaigns")
async def list_campaigns(user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)):
    rows = list((await session.execute(
        select(Campaign).where(Campaign.user_id == user.id))).scalars())
    return [{"id": c.id, "name": c.name, "created_at": str(c.created_at)} for c in rows]


# ------------------------------------------------------------------ character
class CharacterCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    race: str
    char_class: str
    origin: str
    seed: int | None = None


@router.post("/campaigns/{campaign_id}/character")
async def create_character(campaign_id: str, body: CharacterCreate,
                           user: User = Depends(current_user),
                           session: AsyncSession = Depends(get_session)):
    campaign = await _owned_campaign(session, campaign_id, user)
    existing = (await session.execute(select(Character).where(
        Character.campaign_id == campaign_id))).scalar_one_or_none()
    if existing:
        raise HTTPException(409, "Campaign already has a character")
    try:
        from app.engine.dice import seeded_rng
        sheet = chargen.build_character(body.name, body.race, body.char_class,
                                        body.origin, rng=seeded_rng(body.seed))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e

    items = sheet.pop("starting_items")
    location = sheet.pop("location")
    character = Character(campaign_id=campaign.id, location=location, **sheet)
    session.add(character)
    await session.flush()
    for item in items:
        session.add(InventoryItem(character_id=character.id, name=item["name"],
                                  slug=item["slug"], quantity=item.get("quantity", 1),
                                  props={k: v for k, v in item.items()
                                         if k not in ("name", "slug", "quantity")}))
    opening = world.ORIGIN_OPENINGS[body.origin]
    q = opening["quest"]
    session.add(Quest(campaign_id=campaign.id, slug=q["slug"], title=q["title"],
                      description=q["description"]))
    await memory.record_event(session, campaign.id, 0, "narration",
                              {"text": opening["hook"], "route": "opening"})
    await memory.remember(session, campaign.id, 0,
                          f"{character.name} began as {body.origin} at "
                          f"{world.LOCATIONS[location]['name']}.", salience=0.9)
    await session.commit()
    return {"character_id": character.id, "opening": opening["hook"],
            "sheet": await _sheet(session, campaign, character)}


@router.get("/campaigns/{campaign_id}/state")
async def get_state(campaign_id: str, user: User = Depends(current_user),
                    session: AsyncSession = Depends(get_session)):
    campaign = await _owned_campaign(session, campaign_id, user)
    character = await _character(session, campaign_id)
    return await _sheet(session, campaign, character)


@router.get("/campaigns/{campaign_id}/log")
async def get_log(campaign_id: str, limit: int = 50,
                  user: User = Depends(current_user),
                  session: AsyncSession = Depends(get_session)):
    await _owned_campaign(session, campaign_id, user)
    stmt = (select(Event).where(Event.campaign_id == campaign_id,
                                Event.kind.in_(("player_action", "narration")))
            .order_by(Event.id.desc()).limit(min(limit, 200)))
    events = list(reversed(list((await session.execute(stmt)).scalars())))
    return [{"turn": e.turn, "kind": e.kind, "text": e.payload.get("text", ""),
             "citations": e.payload.get("citations", [])} for e in events]


@router.get("/campaigns/{campaign_id}/cost")
async def get_cost(campaign_id: str, user: User = Depends(current_user),
                   session: AsyncSession = Depends(get_session)):
    await _owned_campaign(session, campaign_id, user)
    stmt = select(
        func.coalesce(func.sum(CostRecord.cost_usd), 0.0),
        func.coalesce(func.sum(CostRecord.input_tokens), 0),
        func.coalesce(func.sum(CostRecord.output_tokens), 0),
        func.count(),
    ).where(CostRecord.campaign_id == campaign_id)
    cost, tin, tout, calls = (await session.execute(stmt)).one()
    by_model = (await session.execute(
        select(CostRecord.model, func.count(), func.coalesce(func.sum(CostRecord.cost_usd), 0.0))
        .where(CostRecord.campaign_id == campaign_id).group_by(CostRecord.model))).all()
    return {"spent_usd": round(float(cost), 4),
            "budget_usd": get_settings().session_budget_usd,
            "input_tokens": int(tin), "output_tokens": int(tout), "llm_calls": int(calls),
            "by_model": [{"model": m, "calls": c, "usd": round(float(u), 4)}
                         for m, c, u in by_model]}


# ----------------------------------------------------------------------- play
class TurnInput(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    seed: int | None = None


@router.post("/campaigns/{campaign_id}/turn")
async def play_turn(campaign_id: str, body: TurnInput,
                    user: User = Depends(current_user),
                    session: AsyncSession = Depends(get_session)):
    """SSE stream: route → retrieved → tool_call/tool_result* → continuity →
    narration → state → done."""
    campaign = await _owned_campaign(session, campaign_id, user)
    character = await _character(session, campaign_id)
    if not character.alive:
        raise HTTPException(409, "Your character has fallen. Start a new campaign.")

    queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue()

    async def emit(event: str, data: dict) -> None:
        await queue.put((event, data))

    async def run() -> None:
        # own session: the request session closes when the response starts streaming
        async with session_factory()() as turn_session:
            try:
                c = await turn_session.get(Campaign, campaign.id)
                ch = await turn_session.get(Character, character.id)
                orch = GameOrchestrator(get_model_router())
                await orch.run_turn(turn_session, c, ch, body.text,
                                    emit=emit, seed=body.seed)
                await emit("state", await _sheet(turn_session, c, ch))
            except BudgetExceeded as e:
                await emit("budget_exceeded", {"spent": e.spent, "budget": e.budget})
            except Exception:
                log.exception("turn failed")
                await emit("error", {"message": "The DM stumbles — try again."})
            finally:
                await queue.put(None)

    async def stream():
        task = asyncio.create_task(run())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event, data = item
                yield f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"
            yield "event: done\ndata: {}\n\n"
        finally:
            await task

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# -------------------------------------------------------------------- helpers
async def _owned_campaign(session: AsyncSession, campaign_id: str, user: User) -> Campaign:
    campaign = await session.get(Campaign, campaign_id)
    if not campaign or campaign.user_id != user.id:
        raise HTTPException(404, "Campaign not found")
    return campaign


async def _character(session: AsyncSession, campaign_id: str) -> Character:
    character = (await session.execute(select(Character).where(
        Character.campaign_id == campaign_id))).scalar_one_or_none()
    if not character:
        raise HTTPException(409, "Create a character first")
    return character


async def _sheet(session: AsyncSession, campaign: Campaign, character: Character) -> dict:
    items = list((await session.execute(select(InventoryItem).where(
        InventoryItem.character_id == character.id))).scalars())
    quests = list((await session.execute(select(Quest).where(
        Quest.campaign_id == campaign.id))).scalars())
    party = list((await session.execute(select(NPC).where(
        NPC.campaign_id == campaign.id, NPC.kind == "companion"))).scalars())
    loc = world.LOCATIONS.get(character.location, {})
    return {
        "campaign": {"id": campaign.id, "name": campaign.name,
                     "story_summary": campaign.story_summary},
        "character": {
            "id": character.id, "name": character.name, "race": character.race,
            "char_class": character.char_class, "origin": character.origin,
            "level": character.level, "xp": character.xp, "gold": character.gold,
            "hp": character.hp, "max_hp": character.max_hp,
            "armor_class": character.armor_class, "abilities": character.abilities,
            "proficiencies": character.proficiencies, "alive": character.alive,
            "location": {"slug": character.location, "name": loc.get("name"),
                         "exits": [world.LOCATIONS[c]["name"]
                                   for c in loc.get("connects", [])]},
        },
        "inventory": [{"name": i.name, "quantity": i.quantity, "equipped": i.equipped}
                      for i in items],
        "quests": [{"slug": q.slug, "title": q.title, "description": q.description,
                    "status": q.status} for q in quests],
        "companions": [{"slug": n.slug, "name": n.name, "in_party": n.in_party,
                        "relationship": n.relationship_score, "alive": n.alive,
                        "location": n.location} for n in party],
        "state_block": await build_state_block(session, campaign, character),
    }


@router.get("/meta/creation-options")
async def creation_options():
    return {"races": sorted(chargen.RACES), "classes": sorted(chargen.CLASSES),
            "origins": [
                {"slug": o, "hook": world.ORIGIN_OPENINGS[o]["hook"][:180] + "…"}
                for o in chargen.ORIGINS]}
