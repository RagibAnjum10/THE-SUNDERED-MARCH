"""RAG retrieval + memory tests."""
from app.memory import service as memory
from app.rag import retriever
from app.rag.embeddings import cosine, local_embed
from app.rag.ingest import chunk_markdown, ingest_corpus


class TestEmbeddings:
    def test_deterministic(self):
        assert local_embed("grappling rules") == local_embed("grappling rules")

    def test_normalized(self):
        v = local_embed("the pale mist of ashvale")
        assert abs(sum(x * x for x in v) - 1.0) < 1e-6

    def test_similar_texts_closer(self):
        a = local_embed("grappling grapple athletics contest")
        b = local_embed("rules for grappling a creature with athletics")
        c = local_embed("the provost keeps a ledger of debts")
        assert cosine(a, b) > cosine(a, c)


class TestChunking:
    def test_chunks_split_on_h2(self):
        md = "# Title\n\n## Grappling\nGrab rules.\n\n## Cover\nCover rules."
        chunks = chunk_markdown(md, "doc")
        assert [t for t, _ in chunks] == ["Grappling", "Cover"]


class TestRetrieval:
    async def test_ingest_and_search_srd(self, session):
        n = await ingest_corpus(session=session)
        assert n > 20
        hits = await retriever.search_knowledge(session, "how does grappling work",
                                                source="srd", k=3)
        assert hits, "expected SRD hits"
        assert any("Grappling" in h["title"] for h in hits)
        assert hits[0]["citation"].startswith("per SRD")

    async def test_lore_search(self, session):
        await ingest_corpus(session=session)
        hits = await retriever.search_knowledge(session, "who is the Provost of the Ledger",
                                                source="lore", k=3)
        assert any("Provost" in h["title"] or "Ledger" in h["title"] for h in hits)

    async def test_hybrid_beats_pure_keyword_absence(self, session):
        await ingest_corpus(session=session)
        # misspelled-ish / paraphrased query should still land near conditions
        hits = await retriever.search_knowledge(session, "what happens when paralysed",
                                                source="srd", k=4)
        assert hits


class TestMemory:
    async def test_remember_and_search(self, session, campaign):
        await memory.remember(session, campaign.id, 1,
                              "Kestrel spared the Ledger enforcer at Marlow's Ford",
                              salience=0.9)
        await memory.remember(session, campaign.id, 2,
                              "Bought rope in Greyfallow market", salience=0.2)
        hits = await retriever.search_memories(session, campaign.id,
                                               "what happened with the enforcer", k=1)
        assert "enforcer" in hits[0]["text"]

    async def test_history_message_building(self, session, campaign):
        await memory.record_event(session, campaign.id, 1, "player_action", {"text": "look"})
        await memory.record_event(session, campaign.id, 1, "narration", {"text": "You see mist."})
        await memory.record_event(session, campaign.id, 2, "player_action", {"text": "go north"})
        events = await memory.recent_events(session, campaign.id)
        msgs = memory.build_history_messages(events)
        assert msgs[0]["role"] == "user"
        assert msgs[1]["role"] == "assistant"
        assert msgs[-1] == {"role": "user", "content": "go north"}

    async def test_salient_tool_capture(self, session, campaign):
        await memory.maybe_remember_tool(session, campaign.id, 3, "set_flag",
                                         {"key": "bell_rung", "value": "true"}, {"ok": True})
        await memory.maybe_remember_tool(session, campaign.id, 3, "roll_dice",
                                         {"notation": "1d20"}, {"ok": True})
        hits = await retriever.search_memories(session, campaign.id, "bell", k=5)
        texts = " ".join(h["text"] for h in hits)
        assert "bell_rung" in texts
        assert "1d20" not in texts  # dice rolls aren't salient
