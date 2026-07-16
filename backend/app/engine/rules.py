"""5e SRD-derived core rules, implemented as pure functions.

Source of mechanics: System Reference Document 5.1 (CC-BY-4.0, Wizards of
the Coast). The LLM never computes any of this — it calls tools that call
these functions.
"""
from __future__ import annotations

from app.engine import dice

ABILITIES = ["str", "dex", "con", "int", "wis", "cha"]

SKILLS = {
    "athletics": "str",
    "acrobatics": "dex",
    "stealth": "dex",
    "sleight_of_hand": "dex",
    "arcana": "int",
    "history": "int",
    "investigation": "int",
    "nature": "int",
    "religion": "int",
    "animal_handling": "wis",
    "insight": "wis",
    "medicine": "wis",
    "perception": "wis",
    "survival": "wis",
    "deception": "cha",
    "intimidation": "cha",
    "performance": "cha",
    "persuasion": "cha",
}

CONDITIONS = [
    "blinded", "charmed", "deafened", "frightened", "grappled", "incapacitated",
    "invisible", "paralyzed", "petrified", "poisoned", "prone", "restrained",
    "stunned", "unconscious",
]

XP_THRESHOLDS = {  # level -> total XP required (SRD table)
    1: 0, 2: 300, 3: 900, 4: 2700, 5: 6500, 6: 14000, 7: 23000, 8: 34000,
    9: 48000, 10: 64000,
}


def ability_modifier(score: int) -> int:
    return (score - 10) // 2


def proficiency_bonus(level: int) -> int:
    return 2 + (max(level, 1) - 1) // 4


def level_for_xp(xp: int) -> int:
    level = 1
    for lvl, threshold in XP_THRESHOLDS.items():
        if xp >= threshold:
            level = lvl
    return level


def skill_check(
    abilities: dict[str, int],
    skill: str,
    dc: int,
    level: int = 1,
    proficient: bool = False,
    rng=None,
    advantage: str | None = None,
) -> dict:
    if skill not in SKILLS:
        raise ValueError(f"Unknown skill: {skill}")
    ability = SKILLS[skill]
    mod = ability_modifier(abilities.get(ability, 10))
    if proficient:
        mod += proficiency_bonus(level)
    r = dice.roll(f"1d20{mod:+d}" if mod else "1d20", rng=rng, advantage=advantage)
    return {
        "skill": skill,
        "ability": ability,
        "dc": dc,
        "roll": r.to_dict(),
        "success": r.critical or (not r.fumble and r.total >= dc),
    }


def saving_throw(
    abilities: dict[str, int],
    ability: str,
    dc: int,
    level: int = 1,
    proficient: bool = False,
    rng=None,
    advantage: str | None = None,
) -> dict:
    if ability not in ABILITIES:
        raise ValueError(f"Unknown ability: {ability}")
    mod = ability_modifier(abilities.get(ability, 10))
    if proficient:
        mod += proficiency_bonus(level)
    r = dice.roll(f"1d20{mod:+d}" if mod else "1d20", rng=rng, advantage=advantage)
    return {"ability": ability, "dc": dc, "roll": r.to_dict(), "success": r.total >= dc}


def attack_roll(
    attacker_abilities: dict[str, int],
    target_ac: int,
    level: int = 1,
    proficient: bool = True,
    finesse: bool = False,
    rng=None,
    advantage: str | None = None,
) -> dict:
    ability = "dex" if finesse else "str"
    mod = ability_modifier(attacker_abilities.get(ability, 10))
    if proficient:
        mod += proficiency_bonus(level)
    r = dice.roll(f"1d20{mod:+d}" if mod else "1d20", rng=rng, advantage=advantage)
    hit = r.critical or (not r.fumble and r.total >= target_ac)
    return {"target_ac": target_ac, "roll": r.to_dict(), "hit": hit, "critical": r.critical}


def damage_roll(damage_dice: str, ability_mod: int = 0, critical: bool = False, rng=None) -> dict:
    n, sides, mod = dice.parse(damage_dice)
    if critical:
        n *= 2  # SRD: crits double the damage dice, not the modifier
    r = dice.roll(f"{n}d{sides}{mod:+d}" if mod else f"{n}d{sides}", rng=rng)
    total = max(0, r.total + ability_mod)
    return {"roll": r.to_dict(), "ability_mod": ability_mod, "total": total, "critical": critical}
