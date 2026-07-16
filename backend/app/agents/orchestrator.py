"""LangGraph turn orchestrator.

A player turn is routed through specialist agents:

    route ──► retrieve ──► narrator / npc / rules ──► continuity ──► finalize
   (cheap)    (RAG+memory)  (strong model + tools)     (cheap)       (persist)

- route: heuristic-first classification (cheap-model fallback).
- retrieve: hybrid RAG over SRD+lore, plus vector memories.
- narrator/npc: strong model with the full tool belt; the tool loop is where
  "creativity from the LLM, correctness from code" happens.
- continuity: cheap model compares the draft against authoritative state and
  forces one revision on hard contradictions.
- finalize: event log, salient memories, rolling summary.

If langgraph isn't importable the same nodes run sequentially — the graph is
topology, not logic.
"""
from __future__ import annotations

import json
import random
import re
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import prompts
from app.agents.encounter import design_encounter
from app.config import get_settings
from app.content import world
from app.db.models import NPC, Campaign, Character, InventoryItem, Quest, WorldFlag
from app.llm.router import ModelRouter
from app.memory import service as memory
from app.rag import retriever
from app.tools.executor import COMBAT_FLAG, ToolExecutor
from app.tools.schemas import anthropic_tool_specs

MAX_TOOL_ITERATIONS = 8
Emit = Callable[[str, dict], Awaitable[None]]


async def _noop_emit(event: str, data: dict) -> None:
    return None


class GameOrchestrator:
    def __init__(self, router: ModelRouter):
        self.router = router

    # ------------------------------------------------------------ public API
    async def run_turn(self, session: AsyncSession, campaign: Campaign,
                       character: Character, player_input: str,
                       emit: Emit | None = None, seed: int | None = None) -> dict:
        state: dict[str, Any] = {
            "player_input": player_input.strip()[:2000],
            "route": "narrative",
            "retrieved": [], "memories": [], "citations": [],
            "narration": "", "tool_events": [], "issues": [],
        }
        ctx = _TurnContext(
            session=session, campaign=campaign, character=character,
            router=self.router, emit=emit or _noop_emit,
            rng=random.Random(seed) if seed is not None else random.Random(),
            turn=await memory.turn_count(session, campaign.id) + 1,
        )
        nodes = [self._route, self._retrieve, self._act, self._continuity, self._finalize]
        graph = _try_build_langgraph(nodes, ctx)
        if graph is not None:
            state = await graph.ainvoke(state)
        else:
            for node in nodes:
                state = await node(state, ctx)
        return {
            "narration": state["narration"],
            "route": state["route"],
            "citations": state["citations"],
            "tool_events": state["tool_events"],
            "turn": ctx.turn,
        }

    # ----------------------------------------------------------------- nodes
    async def _route(self, state: dict, ctx: _TurnContext) -> dict:
        text = state["player_input"].lower()
        route = None
        if await _combat_active(ctx.session, ctx.campaign.id):
            route = "combat"
        elif re.search(r"\b(attack|strike|stab|shoot|fight|swing|charge)\b", text):
            route = "combat"
        elif re.search(r"\b(what are the rules|how does|rule for|per srd|can i grapple)\b", text):
            route = "rules"
        else:
            npc = await _addressed_npc(ctx.session, ctx.campaign.id, ctx.character.location, text)
            if npc is not None:
                route = "npc"
                state["npc_slug"] = npc.slug
        if route is None:
            route = "narrative"
        state["route"] = route
        await ctx.emit("route", {"route": route})
        return state

    async def _retrieve(self, state: dict, ctx: _TurnContext) -> dict:
        query = state["player_input"]
        state["retrieved"] = await retriever.search_knowledge(ctx.session, query, "any", k=3)
        state["memories"] = await retriever.search_memories(ctx.session, ctx.campaign.id,
                                                            query, k=4)
        await ctx.emit("retrieved", {
            "chunks": [c["citation"] for c in state["retrieved"]],
            "memories": len(state["memories"])})
        return state

    async def _act(self, state: dict, ctx: _TurnContext) -> dict:
        if state["route"] == "rules":
            return await self._answer_rules(state, ctx)
        system = await self._build_system(state, ctx)
        state["narration"] = await self._tool_loop(state, ctx, system,
                                                   role="npc" if state["route"] == "npc"
                                                   else "narrator")
        return state

    async def _continuity(self, state: dict, ctx: _TurnContext) -> dict:
        if state["route"] == "rules" or not state["narration"]:
            return state
        state_block = await build_state_block(ctx.session, ctx.campaign, ctx.character)
        mem_lines = "\n".join(m["text"] for m in state["memories"]) or "(none)"
        resp = await ctx.router.complete(
            ctx.session, ctx.campaign.id, role="continuity",
            system=prompts.CONTINUITY_SYSTEM,
            messages=[{"role": "user", "content":
                       f"AUTHORITATIVE STATE:\n{state_block}\n\nRECENT MEMORIES:\n{mem_lines}"
                       f"\n\nDRAFT:\n{state['narration']}"}],
            max_tokens=300, temperature=0.0)
        verdict = resp.text.strip()
        if verdict.upper().startswith("CONTRADICTION"):
            issues = verdict.split(":", 1)[-1].strip()
            state["issues"].append(issues)
            await ctx.emit("continuity", {"ok": False, "issues": issues})
            system = await self._build_system(state, ctx)
            revision = await ctx.router.complete(
                ctx.session, ctx.campaign.id, role="narrator", system=system,
                messages=[{"role": "user", "content": state["player_input"]},
                          {"role": "assistant", "content": state["narration"]},
                          {"role": "user",
                           "content": prompts.REVISION_INSTRUCTION.format(issues=issues)}],
                max_tokens=900, temperature=0.6)
            if revision.text.strip():
                state["narration"] = revision.text.strip()
        else:
            await ctx.emit("continuity", {"ok": True})
        return state

    async def _finalize(self, state: dict, ctx: _TurnContext) -> dict:
        await memory.record_event(ctx.session, ctx.campaign.id, ctx.turn,
                                  "player_action", {"text": state["player_input"]})
        await memory.record_event(ctx.session, ctx.campaign.id, ctx.turn,
                                  "narration", {"text": state["narration"],
                                                "route": state["route"],
                                                "citations": state["citations"]})
        for te in state["tool_events"]:
            await memory.maybe_remember_tool(ctx.session, ctx.campaign.id, ctx.turn,
                                             te["tool"], te["input"], te["result"])
        if await memory.needs_summarization(ctx.session, ctx.campaign.id):
            await memory.summarize_history(ctx.session, ctx.router, ctx.campaign)
        await ctx.session.commit()
        await ctx.emit("narration", {"text": state["narration"],
                                     "citations": state["citations"]})
        return state

    # --------------------------------------------------------------- helpers
    async def _answer_rules(self, state: dict, ctx: _TurnContext) -> dict:
        hits = await retriever.search_knowledge(ctx.session, state["player_input"], "any", k=4)
        state["citations"] = [h["citation"] for h in hits]
        context = "\n\n".join(f"[{h['citation']}]\n{h['text']}" for h in hits) or "(no matches)"
        resp = await ctx.router.complete(
            ctx.session, ctx.campaign.id, role="router",
            system=("Answer the player's rules/lore question STRICTLY from the provided "
                    "excerpts. Cite each fact like (per SRD: <title>). If the excerpts "
                    "don't cover it, say so — do not invent mechanics."),
            messages=[{"role": "user",
                       "content": f"EXCERPTS:\n{context}\n\nQUESTION: {state['player_input']}"}],
            max_tokens=600, temperature=0.2, cacheable=True)
        state["narration"] = resp.text.strip()
        return state

    async def _build_system(self, state: dict, ctx: _TurnContext) -> str:
        state_block = await build_state_block(ctx.session, ctx.campaign, ctx.character)
        lore = "\n\n".join(f"[{c['citation']}]\n{c['text']}" for c in state["retrieved"])
        mems = "\n".join(f"- {m['text']}" for m in state["memories"]) or "(none yet)"
        summary = ctx.campaign.story_summary or "(campaign just began)"

        base = prompts.NARRATOR_SYSTEM
        if state["route"] == "npc" and state.get("npc_slug"):
            npc = await _get_npc(ctx.session, ctx.campaign.id, state["npc_slug"])
            if npc:
                npc_mems = await retriever.search_memories(
                    ctx.session, ctx.campaign.id, npc.name, k=3)
                base = prompts.NPC_SYSTEM_TEMPLATE.format(
                    name=npc.name, personality=npc.personality,
                    relationship=npc.relationship_score,
                    npc_memories="; ".join(m["text"] for m in npc_mems) or "first meeting")
        if state["route"] == "combat" and not await _combat_active(ctx.session, ctx.campaign.id):
            enc = design_encounter(ctx.character.level, "medium", ctx.character.location,
                                   rng=ctx.rng)
            base += (f"\n\nENCOUNTER ARCHITECT SUGGESTION (use start_combat if a fight "
                     f"begins): enemies {enc.enemy_slugs} (difficulty {enc.difficulty}, "
                     f"XP budget {enc.xp_budget}).")

        return (f"{base}\n\n=== STORY SO FAR ===\n{summary}\n\n"
                f"=== AUTHORITATIVE STATE ===\n{state_block}\n\n"
                f"=== RELEVANT RULES & LORE (cite when used) ===\n{lore or '(none retrieved)'}\n\n"
                f"=== RELEVANT MEMORIES ===\n{mems}")

    async def _tool_loop(self, state: dict, ctx: _TurnContext, system: str, role: str) -> str:
        events = await memory.recent_events(ctx.session, ctx.campaign.id,
                                            limit=get_settings().max_history_messages)
        messages = memory.build_history_messages(events)
        messages.append({"role": "user", "content": state["player_input"]})

        executor = ToolExecutor(ctx.session, ctx.campaign.id, ctx.character,
                                turn=ctx.turn, rng=ctx.rng,
                                retriever=lambda s, q, source="any", k=4:
                                retriever.search_knowledge(s, q, source, k))
        tools = anthropic_tool_specs()
        final_text = ""

        for _ in range(MAX_TOOL_ITERATIONS):
            resp = await ctx.router.complete(ctx.session, ctx.campaign.id, role=role,
                                             system=system, messages=messages,
                                             tools=tools, max_tokens=1200)
            if not resp.tool_calls:
                final_text = resp.text.strip()
                break
            messages.append({"role": "assistant", "content": resp.raw_content})
            results_block = []
            for call in resp.tool_calls:
                await ctx.emit("tool_call", {"tool": call.name, "input": call.input})
                result = await executor.execute(call.name, call.input)
                if call.name == "query_rules" and result.get("ok"):
                    state["citations"].extend(r["citation"] for r in result["results"])
                state["tool_events"].append({"tool": call.name, "input": call.input,
                                             "result": result})
                await ctx.emit("tool_result", {"tool": call.name, "result": result})
                results_block.append({"type": "tool_result", "tool_use_id": call.id,
                                      "content": json.dumps(result, default=str)})
            messages.append({"role": "user", "content": results_block})
        else:
            final_text = "(The DM pauses, gathering the threads of too many dice…)"

        state["citations"] = list(dict.fromkeys(state["citations"]))
        return final_text


class _TurnContext:
    def __init__(self, session, campaign, character, router, emit, rng, turn):
        self.session, self.campaign, self.character = session, campaign, character
        self.router, self.emit, self.rng, self.turn = router, emit, rng, turn


# ------------------------------------------------------------------ shared
async def build_state_block(session: AsyncSession, campaign: Campaign,
                            character: Character) -> str:
    items = list((await session.execute(
        select(InventoryItem).where(InventoryItem.character_id == character.id))).scalars())
    quests = list((await session.execute(
        select(Quest).where(Quest.campaign_id == campaign.id,
                            Quest.status == "active"))).scalars())
    flags = list((await session.execute(
        select(WorldFlag).where(WorldFlag.campaign_id == campaign.id))).scalars())
    party = list((await session.execute(
        select(NPC).where(NPC.campaign_id == campaign.id, NPC.in_party.is_(True)))).scalars())
    loc = world.LOCATIONS.get(character.location, {})

    inv = ", ".join(f"{i.name} x{i.quantity}" for i in items) or "nothing"
    return "\n".join([
        f"CHARACTER: {character.name} — {character.race} {character.char_class}, "
        f"level {character.level} ({character.xp} XP), origin: {character.origin}",
        f"HP: {character.hp}/{character.max_hp} | AC: {character.armor_class} | "
        f"Gold: {character.gold} | Alive: {character.alive}",
        f"ABILITIES: {character.abilities}",
        f"PROFICIENCIES: {', '.join(character.proficiencies or [])}",
        f"INVENTORY: {inv}",
        f"LOCATION: {loc.get('name', character.location)} — exits: "
        f"{[world.LOCATIONS[c]['name'] for c in loc.get('connects', [])]}",
        f"PARTY: {', '.join(f'{n.name} (rel {n.relationship_score})' for n in party) or 'alone'}",
        f"ACTIVE QUESTS: {'; '.join(f'{q.title} [{q.slug}]' for q in quests) or 'none'}",
        "WORLD FLAGS: " + ("; ".join(
            f"{f.key}={f.value}" for f in flags if not f.key.startswith("__")) or "none"),
    ])


async def _combat_active(session: AsyncSession, campaign_id: str) -> bool:
    stmt = select(WorldFlag).where(WorldFlag.campaign_id == campaign_id,
                                   WorldFlag.key == COMBAT_FLAG)
    flag = (await session.execute(stmt)).scalar_one_or_none()
    return bool(flag and flag.value == "active")


async def _addressed_npc(session: AsyncSession, campaign_id: str, location: str,
                         text: str) -> NPC | None:
    stmt = select(NPC).where(NPC.campaign_id == campaign_id, NPC.alive.is_(True))
    npcs = list((await session.execute(stmt)).scalars())
    for npc in npcs:
        here = npc.in_party or npc.location == location
        first_name = npc.name.split()[0].lower()
        if here and (first_name in text or npc.slug.replace("_", " ") in text):
            return npc
    return None


async def _get_npc(session: AsyncSession, campaign_id: str, slug: str) -> NPC | None:
    stmt = select(NPC).where(NPC.campaign_id == campaign_id, NPC.slug == slug)
    return (await session.execute(stmt)).scalar_one_or_none()


def _try_build_langgraph(nodes, ctx):
    """Build the LangGraph StateGraph; return None to fall back to sequential."""
    try:
        from langgraph.graph import END, StateGraph
    except ImportError:
        return None

    def bind(fn):
        async def node(state):
            return await fn(state, ctx)
        return node

    graph = StateGraph(dict)
    names = ["route", "retrieve", "act", "continuity", "finalize"]
    for name, fn in zip(names, nodes, strict=True):
        graph.add_node(name, bind(fn))
    graph.set_entry_point("route")
    for a, b in zip(names, names[1:], strict=False):
        graph.add_edge(a, b)
    graph.add_edge(names[-1], END)
    return graph.compile()
