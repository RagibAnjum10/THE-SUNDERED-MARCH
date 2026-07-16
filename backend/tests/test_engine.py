"""Unit tests: dice, rules, character generation, combat — pure code."""
import pytest

from app.engine import character as chargen
from app.engine import combat, dice, rules


class TestDice:
    def test_parse(self):
        assert dice.parse("2d6+3") == (2, 6, 3)
        assert dice.parse("d20") == (1, 20, 0)
        assert dice.parse("1d8-1") == (1, 8, -1)

    @pytest.mark.parametrize("bad", ["", "d", "0d6", "41d6", "1d1", "1d20+", "banana", "1d20+1d4"])
    def test_invalid(self, bad):
        with pytest.raises(dice.DiceError):
            dice.parse(bad)

    def test_seeded_reproducible(self):
        a = dice.roll("3d6+2", rng=dice.seeded_rng(42))
        b = dice.roll("3d6+2", rng=dice.seeded_rng(42))
        assert a.rolls == b.rolls and a.total == b.total
        assert a.total == sum(a.rolls) + 2

    def test_bounds(self):
        for seed in range(50):
            r = dice.roll("1d20", rng=dice.seeded_rng(seed))
            assert 1 <= r.total <= 20
            assert r.critical == (r.natural == 20)
            assert r.fumble == (r.natural == 1)

    def test_advantage_picks_higher(self):
        for seed in range(30):
            r = dice.roll("1d20", rng=dice.seeded_rng(seed), advantage="advantage")
            assert r.natural == max(r.rolls)
            d = dice.roll("1d20", rng=dice.seeded_rng(seed), advantage="disadvantage")
            assert d.natural == min(d.rolls)


class TestRules:
    def test_ability_modifier(self):
        assert rules.ability_modifier(10) == 0
        assert rules.ability_modifier(8) == -1
        assert rules.ability_modifier(18) == 4
        assert rules.ability_modifier(9) == -1

    def test_proficiency_bonus(self):
        assert rules.proficiency_bonus(1) == 2
        assert rules.proficiency_bonus(4) == 2
        assert rules.proficiency_bonus(5) == 3
        assert rules.proficiency_bonus(9) == 4

    def test_level_for_xp(self):
        assert rules.level_for_xp(0) == 1
        assert rules.level_for_xp(299) == 1
        assert rules.level_for_xp(300) == 2
        assert rules.level_for_xp(900) == 3

    def test_skill_check_math(self):
        abilities = {"dex": 16}
        res = rules.skill_check(abilities, "stealth", dc=10, level=1,
                                proficient=True, rng=dice.seeded_rng(1))
        # modifier must be dex(+3) + prof(+2) = +5
        assert res["roll"]["modifier"] == 5
        assert res["success"] == (res["roll"]["total"] >= 10 or res["roll"]["critical"])

    def test_unknown_skill_rejected(self):
        with pytest.raises(ValueError):
            rules.skill_check({}, "flirting", dc=10)

    def test_crit_doubles_dice_not_modifier(self):
        normal = rules.damage_roll("1d8", ability_mod=3, critical=False,
                                   rng=dice.seeded_rng(5))
        crit = rules.damage_roll("1d8", ability_mod=3, critical=True,
                                 rng=dice.seeded_rng(5))
        assert len(crit["roll"]["rolls"]) == 2 * len(normal["roll"]["rolls"])

    def test_damage_never_negative(self):
        res = rules.damage_roll("1d4", ability_mod=-10, rng=dice.seeded_rng(3))
        assert res["total"] >= 0


class TestCharacter:
    def test_build_valid(self):
        c = chargen.build_character("Aria", "elf", "rogue", "rift_touched",
                                    rng=dice.seeded_rng(9))
        assert c["hp"] == c["max_hp"] >= 1
        assert set(c["abilities"]) == set(rules.ABILITIES)
        assert c["abilities"]["dex"] >= c["abilities"]["cha"] - 2  # rogue prioritizes dex
        assert c["location"] == "ashvale_ruins"
        assert any(i["slug"] == "pale_locket" for i in c["starting_items"])

    def test_racial_bonuses_applied(self):
        a = chargen.build_character("A", "dwarf", "fighter", "remnant_conscript",
                                    rng=dice.seeded_rng(3))
        b = chargen.build_character("B", "human", "fighter", "remnant_conscript",
                                    rng=dice.seeded_rng(3))
        assert a["abilities"]["con"] == b["abilities"]["con"] + 1  # +2 dwarf vs +1 human

    @pytest.mark.parametrize("race,cls,origin", [
        ("orc", "fighter", "rift_touched"),
        ("human", "bard", "rift_touched"),
        ("human", "fighter", "farmer"),
    ])
    def test_invalid_inputs(self, race, cls, origin):
        with pytest.raises(ValueError):
            chargen.build_character("X", race, cls, origin)

    def test_scores_in_range(self):
        for seed in range(20):
            c = chargen.build_character("X", "human", "wizard", "ledger_debtor",
                                        rng=dice.seeded_rng(seed))
            for score in c["abilities"].values():
                assert 4 <= score <= 20


def _combatants():
    return [
        combat.Combatant(id="pc", name="Hero", side="party",
                         abilities={"str": 16, "dex": 14, "con": 14}, ac=16,
                         hp=12, max_hp=12, damage_dice="1d8"),
        combat.Combatant(id="e1", name="Hollow-born", side="enemy",
                         abilities={"str": 12, "dex": 14, "con": 12}, ac=12,
                         hp=11, max_hp=11, damage_dice="1d6+1"),
    ]


class TestCombat:
    def test_initiative_order(self):
        state = combat.start_combat(_combatants(), rng=dice.seeded_rng(11))
        order = state.order()
        assert order[0].initiative >= order[1].initiative

    def test_attack_resolution_and_end(self):
        state = combat.start_combat(_combatants(), rng=dice.seeded_rng(11))
        rng = dice.seeded_rng(2)
        guard = 0
        while not state.over and guard < 100:
            actor = state.current()
            target = next(c for c in state.combatants if c.side != actor.side and c.alive)
            combat.resolve_attack(state, actor.id, target.id, rng=rng)
            combat.advance_turn(state)
            guard += 1
        assert state.over and state.victor in ("party", "enemy")
        loser_side = "enemy" if state.victor == "party" else "party"
        assert all(c.hp == 0 for c in state.combatants if c.side == loser_side)

    def test_cannot_attack_ally_or_corpse(self):
        state = combat.start_combat(_combatants(), rng=dice.seeded_rng(1))
        with pytest.raises(ValueError):
            combat.resolve_attack(state, "pc", "pc", rng=dice.seeded_rng(1))
        state.combatants[1].hp = 0
        with pytest.raises(ValueError):
            combat.resolve_attack(state, "pc", "e1", rng=dice.seeded_rng(1))

    def test_hp_never_negative(self):
        state = combat.start_combat(_combatants(), rng=dice.seeded_rng(4))
        state.combatants[1].hp = 1
        rng = dice.seeded_rng(0)
        for _ in range(20):
            if not state.combatants[1].alive:
                break
            try:
                combat.resolve_attack(state, "pc", "e1", rng=rng)
            except ValueError:
                break
        assert state.combatants[1].hp >= 0
