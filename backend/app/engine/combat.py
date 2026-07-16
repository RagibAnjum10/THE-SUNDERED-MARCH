"""Turn-based combat: initiative, action resolution — all deterministic.

The combat state machine lives in code; the LLM only narrates each beat
from the structured outcome we hand it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.engine import dice, rules


@dataclass
class Combatant:
    id: str
    name: str
    side: str  # "party" | "enemy"
    abilities: dict
    ac: int
    hp: int
    max_hp: int
    level: int = 1
    damage_dice: str = "1d6"
    finesse: bool = False
    initiative: int = 0
    conditions: list = field(default_factory=list)

    @property
    def alive(self) -> bool:
        return self.hp > 0


@dataclass
class CombatState:
    combatants: list[Combatant]
    round: int = 1
    turn_index: int = 0
    over: bool = False
    victor: str | None = None
    log: list[dict] = field(default_factory=list)

    def order(self) -> list[Combatant]:
        return sorted(self.combatants, key=lambda c: (-c.initiative, c.name))

    def current(self) -> Combatant:
        order = [c for c in self.order()]
        return order[self.turn_index % len(order)]

    def to_dict(self) -> dict:
        return {
            "round": self.round,
            "over": self.over,
            "victor": self.victor,
            "current": self.current().id if not self.over else None,
            "order": [
                {"id": c.id, "name": c.name, "side": c.side, "hp": c.hp,
                 "max_hp": c.max_hp, "ac": c.ac, "initiative": c.initiative,
                 "alive": c.alive}
                for c in self.order()
            ],
            "log": self.log[-12:],
        }


def start_combat(combatants: list[Combatant], rng=None) -> CombatState:
    for c in combatants:
        r = dice.roll("1d20", rng=rng)
        c.initiative = r.total + rules.ability_modifier(c.abilities.get("dex", 10))
    state = CombatState(combatants=combatants)
    state.log.append({"event": "combat_start",
                      "order": [c.name for c in state.order()]})
    return state


def resolve_attack(state: CombatState, attacker_id: str, target_id: str, rng=None,
                   advantage: str | None = None) -> dict:
    attacker = _find(state, attacker_id)
    target = _find(state, target_id)
    if not attacker.alive:
        raise ValueError(f"{attacker.name} is down and cannot act")
    if not target.alive:
        raise ValueError(f"{target.name} is already down")
    if attacker.side == target.side:
        raise ValueError("Cannot attack an ally")

    atk = rules.attack_roll(attacker.abilities, target.ac, level=attacker.level,
                            finesse=attacker.finesse, rng=rng, advantage=advantage)
    outcome: dict = {"attacker": attacker.name, "target": target.name, "attack": atk, "damage": None}

    if atk["hit"]:
        ability = "dex" if attacker.finesse else "str"
        dmg = rules.damage_roll(attacker.damage_dice,
                                rules.ability_modifier(attacker.abilities.get(ability, 10)),
                                critical=atk["critical"], rng=rng)
        target.hp = max(0, target.hp - dmg["total"])
        outcome["damage"] = dmg
        outcome["target_hp"] = target.hp
        if target.hp == 0:
            outcome["defeated"] = True

    state.log.append({"event": "attack", **_slim(outcome)})
    _check_end(state)
    return outcome


def advance_turn(state: CombatState) -> dict:
    if state.over:
        return state.to_dict()
    n = len(state.combatants)
    for _ in range(n):
        state.turn_index += 1
        if state.turn_index % n == 0:
            state.round += 1
        if state.current().alive:
            break
    return state.to_dict()


def _find(state: CombatState, cid: str) -> Combatant:
    for c in state.combatants:
        if c.id == cid:
            return c
    raise ValueError(f"No combatant with id {cid!r}")


def _check_end(state: CombatState) -> None:
    party = any(c.alive for c in state.combatants if c.side == "party")
    enemy = any(c.alive for c in state.combatants if c.side == "enemy")
    if not party or not enemy:
        state.over = True
        state.victor = "party" if party else "enemy"
        state.log.append({"event": "combat_end", "victor": state.victor})


def _slim(outcome: dict) -> dict:
    slim = {"attacker": outcome["attacker"], "target": outcome["target"],
            "hit": outcome["attack"]["hit"], "critical": outcome["attack"]["critical"]}
    if outcome.get("damage"):
        slim["damage"] = outcome["damage"]["total"]
        slim["target_hp"] = outcome.get("target_hp")
    return slim
