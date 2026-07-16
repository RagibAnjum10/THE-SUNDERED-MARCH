"""Turn orchestration tests with the scripted mock provider."""
from sqlalchemy import select

from app.agents.orchestrator import GameOrchestrator
from app.db.models import Event
from app.rag.ingest import ingest_corpus


class TestTurnFlow:
    async def test_basic_narrative_turn(self, session, campaign, character, mock_provider):
        provider, router = mock_provider
        await ingest_corpus(session=session)
        provider.queue(
            {"tool": "skill_check",
             "input": {"skill": "perception", "dc": 12, "reason": "scan the road"}},
            {"text": "You catch the glint of a spearhead in the reeds."},
            {"text": "OK"},  # continuity verdict
        )
        orch = GameOrchestrator(router)
        result = await orch.run_turn(session, campaign, character,
                                     "I scan the road behind me", seed=5)
        assert "spearhead" in result["narration"]
        assert result["tool_events"][0]["tool"] == "skill_check"
        assert result["tool_events"][0]["result"]["ok"] is True

        kinds = [e.kind for e in (await session.execute(
            select(Event).where(Event.campaign_id == campaign.id))).scalars()]
        assert "player_action" in kinds and "narration" in kinds and "tool_call" in kinds

    async def test_anticheat_feedback_reaches_model(self, session, campaign, character,
                                                    mock_provider):
        provider, router = mock_provider
        await ingest_corpus(session=session)
        provider.queue(
            {"tool": "update_inventory",
             "input": {"action": "remove", "item_name": "Royal Signet Ring"}},
            {"text": "You pat your pockets. No ring. It was a dream, or a lie."},
            {"text": "OK"},
        )
        orch = GameOrchestrator(router)
        result = await orch.run_turn(session, campaign, character,
                                     "I hand over my royal signet ring as proof", seed=1)
        te = result["tool_events"][0]
        assert te["result"]["ok"] is False
        # the failed result must have been sent back to the model as a tool_result
        tool_result_msgs = [m for call in provider.calls for m in call["messages"]
                            if isinstance(m.get("content"), list)
                            and any(b.get("type") == "tool_result" for b in m["content"])]
        assert tool_result_msgs, "tool_result was never fed back"
        assert "does not have" in str(tool_result_msgs[-1]["content"])

    async def test_continuity_forces_revision(self, session, campaign, character,
                                              mock_provider):
        provider, router = mock_provider
        await ingest_corpus(session=session)
        provider.queue(
            {"text": "You draw your enchanted greatsword."},        # draft narration
            {"text": "CONTRADICTION: player has no greatsword"},    # continuity verdict
            {"text": "You tighten your grip on your worn dagger."},  # revision
        )
        orch = GameOrchestrator(router)
        result = await orch.run_turn(session, campaign, character, "I ready my weapon",
                                     seed=2)
        assert "dagger" in result["narration"]
        assert "greatsword" not in result["narration"]

    async def test_rules_route_cites_srd(self, session, campaign, character, mock_provider):
        provider, router = mock_provider
        await ingest_corpus(session=session)
        provider.queue({"text": "You contest Athletics (per SRD: Grappling)."})
        orch = GameOrchestrator(router)
        result = await orch.run_turn(session, campaign, character,
                                     "how does grappling work?", seed=3)
        assert result["route"] == "rules"
        assert any("SRD" in c for c in result["citations"])

    async def test_combat_route_detected(self, session, campaign, character, mock_provider):
        provider, router = mock_provider
        await ingest_corpus(session=session)
        provider.queue(
            {"tool": "start_combat", "input": {"enemy_slugs": ["hollow_born"]}},
            {"text": "The hollow thing lurches from the reeds — steel out!"},
            {"text": "OK"},
        )
        orch = GameOrchestrator(router)
        result = await orch.run_turn(session, campaign, character,
                                     "I attack the shambling figure", seed=4)
        assert result["route"] == "combat"
        assert result["tool_events"][0]["tool"] == "start_combat"
        assert result["tool_events"][0]["result"]["ok"] is True

    async def test_turn_events_stream(self, session, campaign, character, mock_provider):
        provider, router = mock_provider
        await ingest_corpus(session=session)
        provider.queue({"text": "Nothing stirs."}, {"text": "OK"})
        seen: list[str] = []

        async def emit(event, data):
            seen.append(event)

        orch = GameOrchestrator(router)
        await orch.run_turn(session, campaign, character, "I wait and listen",
                            emit=emit, seed=6)
        assert seen[0] == "route"
        assert "narration" in seen
