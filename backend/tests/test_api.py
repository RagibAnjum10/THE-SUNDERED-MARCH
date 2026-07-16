"""End-to-end API tests over ASGI (no server, no network)."""
import httpx
import pytest_asyncio

from app.main import app


@pytest_asyncio.fixture
async def client(session, mock_provider):  # session fixture wires the test DB
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport,
                                 base_url="http://test") as client:
        yield client


async def _auth(client) -> dict:
    r = await client.post("/api/auth/register",
                          json={"email": "ragib@example.com", "password": "hunter2hunter2"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


class TestAuth:
    async def test_register_login_flow(self, client):
        headers = await _auth(client)
        r = await client.post("/api/auth/login",
                              json={"email": "ragib@example.com",
                                    "password": "hunter2hunter2"})
        assert r.status_code == 200
        r = await client.post("/api/auth/login",
                              json={"email": "ragib@example.com", "password": "wrongwrong1"})
        assert r.status_code == 401
        r = await client.get("/api/campaigns")
        assert r.status_code == 401
        r = await client.get("/api/campaigns", headers=headers)
        assert r.status_code == 200


class TestGameFlow:
    async def test_full_session(self, client, mock_provider):
        provider, _ = mock_provider
        headers = await _auth(client)

        r = await client.post("/api/campaigns", json={"name": "The Widening"},
                              headers=headers)
        assert r.status_code == 200
        cid = r.json()["id"]

        r = await client.get("/api/meta/creation-options")
        assert "rogue" in r.json()["classes"]
        assert len(r.json()["origins"]) == 3

        r = await client.post(f"/api/campaigns/{cid}/character",
                              json={"name": "Kestrel", "race": "human",
                                    "char_class": "rogue", "origin": "ledger_debtor",
                                    "seed": 7}, headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "Marlow's Ford" in body["opening"]
        assert body["sheet"]["character"]["hp"] >= 1

        # duplicate character rejected
        r = await client.post(f"/api/campaigns/{cid}/character",
                              json={"name": "X", "race": "human",
                                    "char_class": "rogue", "origin": "ledger_debtor"},
                              headers=headers)
        assert r.status_code == 409

        r = await client.get(f"/api/campaigns/{cid}/state", headers=headers)
        sheet = r.json()
        assert sheet["character"]["location"]["slug"] == "mirefen_road"
        assert any(q["slug"] == "the_widening" for q in sheet["quests"])
        assert len(sheet["companions"]) == 3

        # play a turn over SSE
        provider.queue({"text": "The rider slows. A Ledger sigil glints."},
                       {"text": "OK"})
        async with client.stream(
                "POST", f"/api/campaigns/{cid}/turn",
                json={"text": "I step off the road and watch the rider", "seed": 1},
                headers=headers) as resp:
            assert resp.status_code == 200
            raw = ""
            async for chunk in resp.aiter_text():
                raw += chunk
        assert "event: narration" in raw
        assert "Ledger sigil" in raw
        assert "event: done" in raw

        r = await client.get(f"/api/campaigns/{cid}/log", headers=headers)
        texts = [e["text"] for e in r.json()]
        assert any("rider" in t for t in texts)

        r = await client.get(f"/api/campaigns/{cid}/cost", headers=headers)
        cost = r.json()
        assert cost["llm_calls"] >= 1
        assert cost["spent_usd"] == 0.0  # mock is free

    async def test_campaign_isolation(self, client):
        headers_a = await _auth(client)
        r = await client.post("/api/auth/register",
                              json={"email": "other@example.com",
                                    "password": "hunter2hunter2"})
        headers_b = {"Authorization": f"Bearer {r.json()['token']}"}
        r = await client.post("/api/campaigns", json={"name": "A's game"},
                              headers=headers_a)
        cid = r.json()["id"]
        r = await client.get(f"/api/campaigns/{cid}/state", headers=headers_b)
        assert r.status_code == 404
