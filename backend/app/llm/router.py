"""Model routing + cost control (Phase 7).

- Role-based routing: 'narrator' → strong model; 'router'/'tools'/'summarizer'
  → cheap model. One provider, two price points.
- Response caching: exact-match cache on (model, system, messages) for
  idempotent calls like rule lookups and summaries.
- Budget: every call is metered against the campaign's session budget;
  exceeding it raises BudgetExceeded, surfaced to the UI as a friendly stop.
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import CostRecord
from app.llm.provider import LLMProvider, LLMResponse

ROLE_MODELS = {
    "narrator": "narrator_model",
    "npc": "narrator_model",
    "router": "router_model",
    "tools": "router_model",
    "summarizer": "router_model",
    "continuity": "router_model",
    "encounter": "router_model",
    "judge": "narrator_model",
}


class BudgetExceeded(RuntimeError):
    def __init__(self, spent: float, budget: float):
        self.spent, self.budget = spent, budget
        super().__init__(f"Session budget exhausted: ${spent:.2f} of ${budget:.2f}")


class ModelRouter:
    def __init__(self, provider: LLMProvider):
        self.provider = provider
        self.settings = get_settings()
        self._cache: dict[str, LLMResponse] = {}

    def model_for(self, role: str) -> str:
        if self.settings.llm_provider == "mock":
            return "mock"
        attr = ROLE_MODELS.get(role, "narrator_model")
        return getattr(self.settings, attr)

    async def complete(
        self,
        session: AsyncSession,
        campaign_id: str,
        role: str,
        system: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.8,
        cacheable: bool = False,
    ) -> LLMResponse:
        await self._enforce_budget(session, campaign_id)
        model = self.model_for(role)

        cache_key = None
        if cacheable:
            cache_key = hashlib.sha256(
                json.dumps([model, system, messages], sort_keys=True, default=str).encode()
            ).hexdigest()
            if cache_key in self._cache:
                cached = self._cache[cache_key]
                await self._record(session, campaign_id, role, model, 0, 0, cached_hit=True)
                return cached

        resp = await self.provider.complete(model, system, messages, tools=tools,
                                            max_tokens=max_tokens, temperature=temperature)
        await self._record(session, campaign_id, role, model,
                           resp.input_tokens, resp.output_tokens)
        if cache_key and not resp.tool_calls:
            self._cache[cache_key] = resp
        return resp

    def cost_of(self, model: str, input_tokens: int, output_tokens: int) -> float:
        inp, out = self.settings.price_table.get(model, (3.0, 15.0))
        return input_tokens * inp / 1e6 + output_tokens * out / 1e6

    async def spent(self, session: AsyncSession, campaign_id: str) -> float:
        stmt = select(func.coalesce(func.sum(CostRecord.cost_usd), 0.0)).where(
            CostRecord.campaign_id == campaign_id)
        return float((await session.execute(stmt)).scalar_one())

    async def _enforce_budget(self, session: AsyncSession, campaign_id: str) -> None:
        budget = self.settings.session_budget_usd
        if budget <= 0:
            return
        spent = await self.spent(session, campaign_id)
        if spent >= budget:
            raise BudgetExceeded(spent, budget)

    async def _record(self, session: AsyncSession, campaign_id: str, role: str,
                      model: str, input_tokens: int, output_tokens: int,
                      cached_hit: bool = False) -> None:
        session.add(CostRecord(
            campaign_id=campaign_id, agent=role, model=model,
            input_tokens=input_tokens, output_tokens=output_tokens,
            cost_usd=0.0 if cached_hit else self.cost_of(model, input_tokens, output_tokens),
            cached=cached_hit))
