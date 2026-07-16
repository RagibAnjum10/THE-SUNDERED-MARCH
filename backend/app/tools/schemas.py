"""Typed tool contracts. The LLM proposes; these schemas + the executor decide.

Every input is validated by Pydantic before touching state. Invalid or
out-of-bounds proposals are rejected and the rejection is fed back to the
model — the player cannot narrate themselves to victory.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.engine import character as chargen
from app.engine import rules


class RollDice(BaseModel):
    """Roll dice (e.g. '1d20+3'). Use for anything with a random outcome."""
    notation: str = Field(pattern=r"^\d{0,2}d\d{1,4}([+-]\d{1,3})?$")
    reason: str = Field(max_length=200)
    advantage: Literal["advantage", "disadvantage"] | None = None


class SkillCheck(BaseModel):
    """Resolve a skill check against a DC for the player character."""
    skill: str
    dc: int = Field(ge=5, le=30)
    advantage: Literal["advantage", "disadvantage"] | None = None
    reason: str = Field(max_length=200)

    @field_validator("skill")
    @classmethod
    def _known_skill(cls, v: str) -> str:
        if v not in rules.SKILLS:
            raise ValueError(f"unknown skill {v!r}; valid: {sorted(rules.SKILLS)}")
        return v


class SavingThrow(BaseModel):
    """Resolve a saving throw for the player character."""
    ability: Literal["str", "dex", "con", "int", "wis", "cha"]
    dc: int = Field(ge=5, le=30)
    reason: str = Field(max_length=200)


class ApplyDamage(BaseModel):
    """Apply damage or healing (negative amount) to the player. Bounded."""
    amount: int = Field(ge=-50, le=50)
    source: str = Field(max_length=120)


class UpdateInventory(BaseModel):
    """Add or remove an item. Removal fails if the player doesn't own it."""
    action: Literal["add", "remove"]
    item_name: str = Field(min_length=1, max_length=120)
    quantity: int = Field(default=1, ge=1, le=20)
    props: dict = Field(default_factory=dict)


class AdjustGold(BaseModel):
    """Add or spend gold. Spending fails if the player can't afford it."""
    amount: int = Field(ge=-1000, le=1000)
    reason: str = Field(max_length=120)


class MovePlayer(BaseModel):
    """Move the player to a known location."""
    location: str = Field(min_length=2, max_length=80)


class SetFlag(BaseModel):
    """Record a world fact (e.g. 'gate_of_greyfallow=opened')."""
    key: str = Field(min_length=2, max_length=120)
    value: str = Field(min_length=1, max_length=255)


class UpdateQuest(BaseModel):
    """Create or update a quest."""
    slug: str = Field(min_length=2, max_length=120)
    title: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=2000)
    status: Literal["active", "completed", "failed"] = "active"


class AwardXP(BaseModel):
    """Award XP for an overcome challenge. Level-ups are computed in code."""
    challenge: Literal["trivial", "easy", "medium", "hard", "deadly"]
    reason: str = Field(max_length=200)


class UpdateRelationship(BaseModel):
    """Shift an NPC's relationship with the player (bounded per call)."""
    npc_slug: str = Field(min_length=2, max_length=80)
    delta: int = Field(ge=-15, le=15)
    reason: str = Field(max_length=200)


class StartCombat(BaseModel):
    """Begin combat with named enemies from the bestiary."""
    enemy_slugs: list[str] = Field(min_length=1, max_length=6)


class CombatAction(BaseModel):
    """Resolve one combat action for the current actor."""
    action: Literal["attack"]
    target_id: str


class QueryRules(BaseModel):
    """Look up rules or lore in the knowledge base (RAG). Cite what you use."""
    query: str = Field(min_length=3, max_length=300)
    source: Literal["srd", "lore", "any"] = "any"


class CreateCharacter(BaseModel):
    """Create the player character. Stats are rolled by the engine."""
    name: str = Field(min_length=1, max_length=80)
    race: str
    char_class: str
    origin: str

    @field_validator("race")
    @classmethod
    def _race(cls, v):
        if v not in chargen.RACES:
            raise ValueError(f"unknown race; valid: {sorted(chargen.RACES)}")
        return v

    @field_validator("char_class")
    @classmethod
    def _cls(cls, v):
        if v not in chargen.CLASSES:
            raise ValueError(f"unknown class; valid: {sorted(chargen.CLASSES)}")
        return v

    @field_validator("origin")
    @classmethod
    def _origin(cls, v):
        if v not in chargen.ORIGINS:
            raise ValueError(f"unknown origin; valid: {chargen.ORIGINS}")
        return v


# name -> schema; used both for validation and to emit provider tool specs
TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    "roll_dice": RollDice,
    "skill_check": SkillCheck,
    "saving_throw": SavingThrow,
    "apply_damage": ApplyDamage,
    "update_inventory": UpdateInventory,
    "adjust_gold": AdjustGold,
    "move_player": MovePlayer,
    "set_flag": SetFlag,
    "update_quest": UpdateQuest,
    "award_xp": AwardXP,
    "update_relationship": UpdateRelationship,
    "start_combat": StartCombat,
    "combat_action": CombatAction,
    "query_rules": QueryRules,
}


def anthropic_tool_specs(names: list[str] | None = None) -> list[dict]:
    """Emit Anthropic tool-use specs straight from the Pydantic schemas."""
    specs = []
    for name, schema in TOOL_SCHEMAS.items():
        if names and name not in names:
            continue
        js = schema.model_json_schema()
        js.pop("title", None)
        specs.append({
            "name": name,
            "description": (schema.__doc__ or "").strip(),
            "input_schema": js,
        })
    return specs
