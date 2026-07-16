"""Tool executor: the ONLY code path that mutates game state.

Guardrails enforced here (not in prompts):
- inputs validated against Pydantic schemas before execution
- you can't remove/use an item you don't own
- you can't spend gold you don't have
- you can't move to a location that isn't adjacent on the world graph
- damage/heal/gold/relationship deltas are bounded per call
- every mutation appends to the event log (event sourcing)
"""
from __future__ import annotations

import json
import random

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.content import world
from app.db.models import NPC, Character, Event, InventoryItem, Quest, WorldFlag
from app.engine import character as chargen
from app.engine import combat as combat_engine
from app.engine import dice, rules
from app.tools.schemas import TOOL_SCHEMAS

COMBAT_FLAG = "__combat_state__"


class ToolExecutor:
    def __init__(self, session: AsyncSession, campaign_id: str, character: Character,
                 turn: int = 0, rng: random.Random | None = None, retriever=None):
        self.session = session
        self.campaign_id = campaign_id
        self.character = character
        self.turn = turn
        self.rng = rng or random.Random()
        self.retriever = retriever  # injected to avoid circular import; used by query_rules

    async def execute(self, tool_name: str, raw_input: dict) -> dict:
        """Validate + dispatch. Always returns a dict; errors are structured,
        fed back to the model, and logged — never raised into the loop."""
        schema = TOOL_SCHEMAS.get(tool_name)
        if schema is None:
            return {"ok": False, "error": f"Unknown tool: {tool_name}"}
        try:
            payload = schema.model_validate(raw_input)
        except ValidationError as e:
            result = {"ok": False, "error": f"Invalid input: {e.errors()[:3]}"}
            await self._log(tool_name, raw_input, result)
            return result

        handler = getattr(self, f"_do_{tool_name}", None)
        if handler is None:
            return {"ok": False, "error": f"No handler for {tool_name}"}
        try:
            result = await handler(payload)
        except Exception as e:  # noqa: BLE001 — surface as structured error
            result = {"ok": False, "error": str(e)}
        await self._log(tool_name, payload.model_dump(), result)
        return result

    # ------------------------------------------------------------------ dice
    async def _do_roll_dice(self, p) -> dict:
        r = dice.roll(p.notation, rng=self.rng, advantage=p.advantage)
        return {"ok": True, "reason": p.reason, **r.to_dict()}

    async def _do_skill_check(self, p) -> dict:
        c = self.character
        res = rules.skill_check(c.abilities, p.skill, p.dc, level=c.level,
                                proficient=p.skill in (c.proficiencies or []),
                                rng=self.rng, advantage=p.advantage)
        return {"ok": True, **res}

    async def _do_saving_throw(self, p) -> dict:
        c = self.character
        res = rules.saving_throw(c.abilities, p.ability, p.dc, level=c.level,
                                 proficient=p.ability in (c.proficiencies or []), rng=self.rng)
        return {"ok": True, **res}

    # ----------------------------------------------------------------- state
    async def _do_apply_damage(self, p) -> dict:
        c = self.character
        before = c.hp
        c.hp = max(0, min(c.max_hp, c.hp - p.amount))
        if c.hp == 0:
            c.alive = False
        return {"ok": True, "source": p.source, "hp_before": before, "hp_after": c.hp,
                "max_hp": c.max_hp, "unconscious": c.hp == 0}

    async def _do_update_inventory(self, p) -> dict:
        slug = p.item_name.lower().replace(" ", "_")
        stmt = select(InventoryItem).where(InventoryItem.character_id == self.character.id,
                                           InventoryItem.slug == slug)
        item = (await self.session.execute(stmt)).scalar_one_or_none()
        if p.action == "add":
            if item:
                item.quantity += p.quantity
            else:
                item = InventoryItem(character_id=self.character.id, name=p.item_name,
                                     slug=slug, quantity=p.quantity, props=p.props)
                self.session.add(item)
            return {"ok": True, "action": "add", "item": p.item_name, "quantity": item.quantity}
        # remove — anti-cheat: must own it
        if not item or item.quantity < p.quantity:
            have = item.quantity if item else 0
            return {"ok": False,
                    "error": f"Player does not have {p.quantity}x {p.item_name!r} (has {have}). "
                             "Narrate accordingly — do not grant the outcome."}
        item.quantity -= p.quantity
        if item.quantity == 0:
            await self.session.delete(item)
        return {"ok": True, "action": "remove", "item": p.item_name, "remaining": item.quantity}

    async def _do_adjust_gold(self, p) -> dict:
        c = self.character
        if c.gold + p.amount < 0:
            return {"ok": False,
                    "error": f"Player has {c.gold} gold; cannot spend {-p.amount}. "
                             "Narrate the shortfall — do not grant the purchase."}
        c.gold += p.amount
        return {"ok": True, "reason": p.reason, "gold": c.gold}

    async def _do_move_player(self, p) -> dict:
        dest = p.location.lower().replace(" ", "_").replace("'", "")
        if dest not in world.LOCATIONS:
            return {"ok": False, "error": f"Unknown location {p.location!r}. "
                    f"Known: {sorted(world.LOCATIONS)}"}
        here = self.character.location
        if dest != here and dest not in world.LOCATIONS.get(here, {}).get("connects", []):
            return {"ok": False,
                    "error": f"{world.LOCATIONS[dest]['name']} is not reachable from "
                             f"{world.LOCATIONS.get(here, {}).get('name', here)}. Adjacent: "
                             f"{world.LOCATIONS.get(here, {}).get('connects', [])}"}
        self.character.location = dest
        return {"ok": True, "location": dest, "name": world.LOCATIONS[dest]["name"],
                "tags": world.LOCATIONS[dest]["tags"]}

    async def _do_set_flag(self, p) -> dict:
        stmt = select(WorldFlag).where(WorldFlag.campaign_id == self.campaign_id,
                                       WorldFlag.key == p.key)
        flag = (await self.session.execute(stmt)).scalar_one_or_none()
        if flag:
            flag.value = p.value
        else:
            self.session.add(WorldFlag(campaign_id=self.campaign_id, key=p.key, value=p.value))
        return {"ok": True, "key": p.key, "value": p.value}

    async def _do_update_quest(self, p) -> dict:
        stmt = select(Quest).where(Quest.campaign_id == self.campaign_id, Quest.slug == p.slug)
        q = (await self.session.execute(stmt)).scalar_one_or_none()
        if q:
            q.status = p.status
            if p.title:
                q.title = p.title
            if p.description:
                q.description = p.description
        else:
            self.session.add(Quest(campaign_id=self.campaign_id, slug=p.slug,
                                   title=p.title or p.slug, description=p.description,
                                   status=p.status))
        return {"ok": True, "slug": p.slug, "status": p.status}

    async def _do_award_xp(self, p) -> dict:
        c = self.character
        gained = chargen.xp_award(p.challenge)
        c.xp += gained
        new_level = rules.level_for_xp(c.xp)
        leveled = new_level > c.level
        if leveled:
            cls = chargen.CLASSES[c.char_class]
            for _ in range(new_level - c.level):
                gain = max(1, cls["hit_die"] // 2 + 1 + rules.ability_modifier(c.abilities["con"]))
                c.max_hp += gain
                c.hp += gain
            c.level = new_level
        return {"ok": True, "xp_gained": gained, "xp_total": c.xp,
                "level": c.level, "leveled_up": leveled}

    async def _do_update_relationship(self, p) -> dict:
        stmt = select(NPC).where(NPC.campaign_id == self.campaign_id, NPC.slug == p.npc_slug)
        npc = (await self.session.execute(stmt)).scalar_one_or_none()
        if not npc:
            return {"ok": False, "error": f"Unknown NPC {p.npc_slug!r}"}
        npc.relationship_score = max(-100, min(100, npc.relationship_score + p.delta))
        return {"ok": True, "npc": npc.name, "relationship": npc.relationship_score,
                "reason": p.reason}

    # ---------------------------------------------------------------- combat
    async def _do_start_combat(self, p) -> dict:
        combatants = [self._player_combatant()]
        for npc in await self._party_npcs():
            combatants.append(self._npc_combatant(npc))
        for i, slug in enumerate(p.enemy_slugs):
            spec = world.BESTIARY.get(slug)
            if not spec:
                return {"ok": False, "error": f"Unknown enemy {slug!r}. "
                        f"Bestiary: {sorted(world.BESTIARY)}"}
            combatants.append(combat_engine.Combatant(
                id=f"enemy_{slug}_{i}", name=spec["name"], side="enemy",
                abilities=spec["abilities"], ac=spec["ac"], hp=spec["hp"],
                max_hp=spec["hp"], damage_dice=spec["damage"]))
        state = combat_engine.start_combat(combatants, rng=self.rng)
        await self._save_combat(state)
        return {"ok": True, "combat": state.to_dict()}

    async def _do_combat_action(self, p) -> dict:
        state = await self._load_combat()
        if state is None:
            return {"ok": False, "error": "No combat in progress. Use start_combat first."}
        actor = state.current()
        try:
            outcome = combat_engine.resolve_attack(state, actor.id, p.target_id, rng=self.rng)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        # sync player HP back to authoritative sheet
        for c in state.combatants:
            if c.id == f"pc_{self.character.id}":
                self.character.hp = c.hp
                if c.hp == 0:
                    self.character.alive = False
        combat_engine.advance_turn(state)
        if state.over:
            await self._clear_combat()
        else:
            await self._save_combat(state)
        return {"ok": True, "outcome": outcome, "combat": state.to_dict()}

    # ------------------------------------------------------------------- rag
    async def _do_query_rules(self, p) -> dict:
        if self.retriever is None:
            return {"ok": False, "error": "Retriever unavailable"}
        hits = await self.retriever(self.session, p.query, source=p.source, k=4)
        return {"ok": True, "results": hits}

    # --------------------------------------------------------------- helpers
    def _player_combatant(self) -> combat_engine.Combatant:
        c = self.character
        weapon = chargen.CLASSES[c.char_class]["weapon"]
        return combat_engine.Combatant(
            id=f"pc_{c.id}", name=c.name, side="party", abilities=c.abilities,
            ac=c.armor_class, hp=c.hp, max_hp=c.max_hp, level=c.level,
            damage_dice=weapon["damage"], finesse=weapon["finesse"])

    def _npc_combatant(self, npc: NPC) -> combat_engine.Combatant:
        s = npc.stats or {}
        return combat_engine.Combatant(
            id=f"npc_{npc.slug}", name=npc.name, side="party",
            abilities=s.get("abilities", {}), ac=s.get("ac", 12), hp=npc.hp,
            max_hp=npc.max_hp, damage_dice=s.get("damage", "1d6"),
            finesse=s.get("finesse", False))

    async def _party_npcs(self) -> list[NPC]:
        stmt = select(NPC).where(NPC.campaign_id == self.campaign_id,
                                 NPC.in_party.is_(True), NPC.alive.is_(True))
        return list((await self.session.execute(stmt)).scalars())

    async def _save_combat(self, state: combat_engine.CombatState) -> None:
        """Marker flag says combat is active; the full state snapshot is
        appended to the event log (latest snapshot wins on load)."""
        await self._do_set_flag(TOOL_SCHEMAS["set_flag"](key=COMBAT_FLAG, value="active"))
        self.session.add(Event(campaign_id=self.campaign_id, turn=self.turn,
                               kind="combat_state", payload={
                                   "round": state.round, "turn_index": state.turn_index,
                                   "over": state.over, "victor": state.victor,
                                   "log": state.log[-20:],
                                   "combatants": [dict(c.__dict__) for c in state.combatants],
                               }))

    async def _load_combat(self) -> combat_engine.CombatState | None:
        stmt = select(WorldFlag).where(WorldFlag.campaign_id == self.campaign_id,
                                       WorldFlag.key == COMBAT_FLAG)
        flag = (await self.session.execute(stmt)).scalar_one_or_none()
        if not flag or flag.value != "active":
            return None
        stmt = (select(Event).where(Event.campaign_id == self.campaign_id,
                                    Event.kind == "combat_state")
                .order_by(Event.id.desc()).limit(1))
        ev = (await self.session.execute(stmt)).scalar_one_or_none()
        if not ev:
            return None
        data = ev.payload
        combatants = [combat_engine.Combatant(**{k: v for k, v in c.items()})
                      for c in data["combatants"]]
        state = combat_engine.CombatState(combatants=combatants, round=data["round"],
                                          turn_index=data["turn_index"], over=data["over"],
                                          victor=data["victor"], log=data["log"])
        return state

    async def _clear_combat(self) -> None:
        stmt = select(WorldFlag).where(WorldFlag.campaign_id == self.campaign_id,
                                       WorldFlag.key == COMBAT_FLAG)
        flag = (await self.session.execute(stmt)).scalar_one_or_none()
        if flag:
            flag.value = "over"

    async def _log(self, tool: str, tool_input: dict, result: dict) -> None:
        self.session.add(Event(campaign_id=self.campaign_id, turn=self.turn, kind="tool_call",
                               payload={"tool": tool, "input": tool_input,
                                        "result": _jsonable(result)}))


def _jsonable(obj):
    try:
        json.dumps(obj)
        return obj
    except (TypeError, ValueError):
        return json.loads(json.dumps(obj, default=str))
