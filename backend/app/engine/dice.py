"""Deterministic-where-it-matters dice.

Rolls accept an optional seed so tests and evals are reproducible.
Notation: 'NdS+M' e.g. '1d20+5', '2d6', 'd8-1'.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

_DICE_RE = re.compile(r"^(?P<n>\d*)d(?P<sides>\d+)(?P<mod>[+-]\d+)?$", re.IGNORECASE)

MAX_DICE = 40
MAX_SIDES = 1000


class DiceError(ValueError):
    pass


@dataclass
class RollResult:
    notation: str
    rolls: list[int] = field(default_factory=list)
    modifier: int = 0
    total: int = 0
    # d20 semantics
    natural: int | None = None
    critical: bool = False
    fumble: bool = False

    def to_dict(self) -> dict:
        return {
            "notation": self.notation,
            "rolls": self.rolls,
            "modifier": self.modifier,
            "total": self.total,
            "natural": self.natural,
            "critical": self.critical,
            "fumble": self.fumble,
        }


def parse(notation: str) -> tuple[int, int, int]:
    m = _DICE_RE.match(notation.strip().replace(" ", ""))
    if not m:
        raise DiceError(f"Invalid dice notation: {notation!r}")
    n = int(m.group("n") or 1)
    sides = int(m.group("sides"))
    mod = int(m.group("mod") or 0)
    if not (1 <= n <= MAX_DICE) or not (2 <= sides <= MAX_SIDES):
        raise DiceError(f"Out-of-range dice: {notation!r}")
    return n, sides, mod


def roll(notation: str, rng: random.Random | None = None, advantage: str | None = None) -> RollResult:
    """advantage: None | 'advantage' | 'disadvantage' (d20 only, per SRD)."""
    rng = rng or random.Random()
    n, sides, mod = parse(notation)

    if advantage in ("advantage", "disadvantage") and sides == 20 and n == 1:
        a, b = rng.randint(1, 20), rng.randint(1, 20)
        pick = max(a, b) if advantage == "advantage" else min(a, b)
        res = RollResult(notation=notation, rolls=[a, b], modifier=mod, total=pick + mod, natural=pick)
        res.critical = pick == 20
        res.fumble = pick == 1
        return res

    rolls = [rng.randint(1, sides) for _ in range(n)]
    res = RollResult(notation=notation, rolls=rolls, modifier=mod, total=sum(rolls) + mod)
    if sides == 20 and n == 1:
        res.natural = rolls[0]
        res.critical = rolls[0] == 20
        res.fumble = rolls[0] == 1
    return res


def seeded_rng(seed: int | str | None) -> random.Random:
    return random.Random(seed)
