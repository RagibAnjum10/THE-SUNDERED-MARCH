"""Guardrail/anti-cheat tests: the executor is the only gate to game state."""
import pytest

from app.engine.dice import seeded_rng
from app.tools.executor import ToolExecutor


@pytest.fixture
def executor(session, campaign, character):
    return ToolExecutor(session, campaign.id, character, turn=1, rng=seeded_rng(42))


class TestAntiCheat:
    async def test_cannot_remove_unowned_item(self, executor):
        res = await executor.execute("update_inventory",
                                     {"action": "remove", "item_name": "Vorpal Sword"})
        assert res["ok"] is False
        assert "does not have" in res["error"]

    async def test_cannot_overspend_gold(self, executor, character):
        res = await executor.execute("adjust_gold",
                                     {"amount": -(character.gold + 100), "reason": "bribe"})
        assert res["ok"] is False
        assert character.gold >= 0

    async def test_cannot_teleport(self, executor, character):
        res = await executor.execute("move_player", {"location": "the_sunder"})
        assert res["ok"] is False  # not adjacent to mirefen_road
        assert character.location == "mirefen_road"

    async def test_adjacent_move_allowed(self, executor, character):
        res = await executor.execute("move_player", {"location": "greyfallow"})
        assert res["ok"] is True
        assert character.location == "greyfallow"

    async def test_damage_bounded_by_schema(self, executor):
        res = await executor.execute("apply_damage", {"amount": 9999, "source": "meteor"})
        assert res["ok"] is False and "Invalid input" in res["error"]

    async def test_hp_clamped(self, executor, character):
        res = await executor.execute("apply_damage",
                                     {"amount": -50, "source": "potion"})  # heal 50
        assert res["ok"] is True
        assert character.hp == character.max_hp  # no overheal

    async def test_unknown_tool(self, executor):
        res = await executor.execute("grant_wish", {})
        assert res["ok"] is False

    async def test_invalid_dice_rejected(self, executor):
        res = await executor.execute("roll_dice", {"notation": "999d999+999", "reason": "x"})
        assert res["ok"] is False


class TestStateMutations:
    async def test_inventory_roundtrip(self, executor, session, character):
        add = await executor.execute("update_inventory",
                                     {"action": "add", "item_name": "Wardstone Shard"})
        assert add["ok"] and add["quantity"] == 1
        rem = await executor.execute("update_inventory",
                                     {"action": "remove", "item_name": "Wardstone Shard"})
        assert rem["ok"] and rem["remaining"] == 0

    async def test_xp_award_and_levelup(self, executor, character):
        for _ in range(3):
            res = await executor.execute("award_xp", {"challenge": "medium", "reason": "won"})
        assert res["xp_total"] == 300
        assert res["level"] == 2 and res["leveled_up"] is True
        assert character.max_hp > 10  # gained HP on level

    async def test_flags_and_quests(self, executor, session):
        f = await executor.execute("set_flag", {"key": "gate_open", "value": "true"})
        assert f["ok"]
        q = await executor.execute("update_quest", {"slug": "paid_in_full",
                                                    "title": "Paid in Full",
                                                    "status": "active"})
        assert q["ok"]
        q2 = await executor.execute("update_quest", {"slug": "paid_in_full",
                                                     "status": "completed"})
        assert q2["status"] == "completed"

    async def test_events_are_logged(self, executor, session, campaign):
        from sqlalchemy import select

        from app.db.models import Event

        await executor.execute("roll_dice", {"notation": "1d20", "reason": "perception"})
        events = list((await session.execute(
            select(Event).where(Event.campaign_id == campaign.id,
                                Event.kind == "tool_call"))).scalars())
        assert len(events) >= 1
        assert events[-1].payload["tool"] == "roll_dice"


class TestCombatTools:
    async def test_full_combat_flow(self, executor, session, character):
        start = await executor.execute("start_combat", {"enemy_slugs": ["hollow_born"]})
        assert start["ok"]
        order = start["combat"]["order"]
        assert any(o["side"] == "party" for o in order)
        assert any(o["side"] == "enemy" for o in order)

        guard = 0
        state = start["combat"]
        while not state["over"] and guard < 60:
            current = next(o for o in state["order"] if o["id"] == state["current"])
            target = next(o for o in state["order"]
                          if o["side"] != current["side"] and o["alive"])
            res = await executor.execute("combat_action",
                                         {"action": "attack", "target_id": target["id"]})
            assert res["ok"], res
            state = res["combat"]
            guard += 1
        assert state["over"] and state["victor"] in ("party", "enemy")

    async def test_unknown_enemy_rejected(self, executor):
        res = await executor.execute("start_combat", {"enemy_slugs": ["tarrasque"]})
        assert res["ok"] is False

    async def test_combat_action_without_combat(self, executor):
        res = await executor.execute("combat_action",
                                     {"action": "attack", "target_id": "e1"})
        assert res["ok"] is False
