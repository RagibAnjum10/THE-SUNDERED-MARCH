"""Encounter Architect: procedurally builds balanced encounters.

Deterministic core (XP-budget packing over the bestiary) + Pydantic-validated
output, so generated content is always structurally valid. An LLM flavor pass
can decorate the result but can never change its mechanics.
"""
from __future__ import annotations

import random

from pydantic import BaseModel, Field

from app.content import world

CHALLENGE_XP = {"trivial": 25, "easy": 50, "medium": 100, "hard": 250, "deadly": 500}
DIFFICULTY_BUDGET = {"easy": 75, "medium": 150, "hard": 300, "deadly": 500}


class EncounterSpec(BaseModel):
    difficulty: str
    enemy_slugs: list[str] = Field(min_length=1, max_length=6)
    xp_budget: int
    xp_spent: int
    location: str


def design_encounter(party_level: int, difficulty: str, location: str,
                     rng: random.Random | None = None) -> EncounterSpec:
    rng = rng or random.Random()
    if difficulty not in DIFFICULTY_BUDGET:
        difficulty = "medium"
    budget = int(DIFFICULTY_BUDGET[difficulty] * (1 + 0.35 * (party_level - 1)))

    tags = world.LOCATIONS.get(location, {}).get("tags", [])
    pool = _pool_for_tags(tags)

    chosen: list[str] = []
    spent = 0
    candidates = sorted(pool, key=lambda s: CHALLENGE_XP[world.BESTIARY[s]["challenge"]],
                        reverse=True)
    while spent < budget * 0.8 and len(chosen) < 6:
        affordable = [s for s in candidates
                      if CHALLENGE_XP[world.BESTIARY[s]["challenge"]] <= budget - spent]
        if not affordable:
            break
        pick = rng.choice(affordable)
        chosen.append(pick)
        spent += CHALLENGE_XP[world.BESTIARY[pick]["challenge"]]
    if not chosen:
        chosen = [min(pool, key=lambda s: CHALLENGE_XP[world.BESTIARY[s]["challenge"]])]
        spent = CHALLENGE_XP[world.BESTIARY[chosen[0]]["challenge"]]

    return EncounterSpec(difficulty=difficulty, enemy_slugs=chosen,
                         xp_budget=budget, xp_spent=spent, location=location)


def _pool_for_tags(tags: list[str]) -> list[str]:
    if "riftwrack" in tags or "rift" in tags or "pale" in tags:
        return ["hollow_born", "hollow_husk", "pale_reaver"]
    if "ledger_atrocity" in tags or "ledger_patrols" in tags:
        return ["ledger_enforcer", "hollow_born"]
    if "remnant" in tags:
        return ["remnant_deserter", "hollow_born"]
    if "choir" in tags:
        return ["choir_cantor", "hollow_born"]
    return ["hollow_born", "remnant_deserter"]
