import os

import pytest
import pytest_asyncio

os.environ["LLM_PROVIDER"] = "mock"
os.environ["EMBEDDING_PROVIDER"] = "local"
os.environ["SESSION_BUDGET_USD"] = "0"

from app.config import get_settings  # noqa: E402
from app.db import session as db_session  # noqa: E402
from app.db.models import Campaign, Character, User  # noqa: E402
from app.engine import character as chargen  # noqa: E402


@pytest_asyncio.fixture
async def session(tmp_path, monkeypatch):
    """Fresh file-backed SQLite DB per test."""
    url = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    db_session.reset_engine()
    await db_session.create_all()
    async with db_session.session_factory()() as s:
        yield s
    db_session.reset_engine()
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def campaign(session):
    user = User(email="test@example.com", password_hash="x")
    session.add(user)
    await session.flush()
    c = Campaign(user_id=user.id, name="Test Campaign")
    session.add(c)
    await session.flush()
    return c


@pytest_asyncio.fixture
async def character(session, campaign):
    from app.db.models import InventoryItem
    from app.engine.dice import seeded_rng

    sheet = chargen.build_character("Kestrel", "human", "fighter",
                                    "ledger_debtor", rng=seeded_rng(7))
    items = sheet.pop("starting_items")
    location = sheet.pop("location")
    ch = Character(campaign_id=campaign.id, location=location, **sheet)
    session.add(ch)
    await session.flush()
    for item in items:
        session.add(InventoryItem(character_id=ch.id, name=item["name"], slug=item["slug"],
                                  quantity=item.get("quantity", 1)))
    await session.flush()
    return ch


@pytest.fixture
def mock_provider():
    from app.llm.provider import MockProvider
    from app.llm.router import ModelRouter

    provider = MockProvider()
    router = ModelRouter(provider)
    # reset singleton so API tests get this router
    import app.api.game as game_module
    game_module._router_singleton = router
    return provider, router
