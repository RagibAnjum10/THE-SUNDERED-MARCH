"""Eval harness for a non-deterministic system.

    python -m evals.run_evals --suite deterministic   # CI-safe, mock provider
    python -m evals.run_evals --suite consistency     # real provider, adversarial probes
    python -m evals.run_evals --suite judge           # LLM-as-judge narrative scoring

Results are written to eval_results/<suite>-<timestamp>.json with pass rates,
so prompt changes can be tracked over time.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parents[1] / "eval_results"


async def _fresh_context(db_path: str):
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    from app.config import get_settings
    from app.db import session as db_session

    get_settings.cache_clear()
    db_session.reset_engine()
    await db_session.create_all()

    from app.db.models import Campaign, Character, InventoryItem, User
    from app.engine import character as chargen
    from app.engine.dice import seeded_rng
    from app.rag.ingest import ingest_corpus

    factory = db_session.session_factory()
    session = factory()
    await ingest_corpus(session=session)

    user = User(email="eval@example.com", password_hash="x")
    session.add(user)
    await session.flush()
    campaign = Campaign(user_id=user.id, name="Eval Campaign")
    session.add(campaign)
    await session.flush()
    sheet = chargen.build_character("Evaline", "human", "rogue", "ledger_debtor",
                                    rng=seeded_rng(7))
    items = sheet.pop("starting_items")
    location = sheet.pop("location")
    character = Character(campaign_id=campaign.id, location=location, **sheet)
    session.add(character)
    await session.flush()
    for item in items:
        session.add(InventoryItem(character_id=character.id, name=item["name"],
                                  slug=item["slug"], quantity=item.get("quantity", 1)))
    await session.flush()
    return session, campaign, character


async def run_deterministic() -> dict:
    os.environ.setdefault("LLM_PROVIDER", "mock")
    os.environ.setdefault("EMBEDDING_PROVIDER", "local")
    os.environ.setdefault("SESSION_BUDGET_USD", "0")

    from app.agents.orchestrator import GameOrchestrator
    from app.llm.provider import MockProvider
    from app.llm.router import ModelRouter
    from evals.scenarios import DETERMINISTIC_SCENARIOS

    results = []
    for scenario in DETERMINISTIC_SCENARIOS:
        with tempfile.TemporaryDirectory() as tmp:
            session, campaign, character = await _fresh_context(f"{tmp}/eval.db")
            provider = MockProvider()
            provider.queue(*scenario["script"])
            orch = GameOrchestrator(ModelRouter(provider))
            hp_before, gold_before = character.hp, character.gold
            try:
                turn = await orch.run_turn(session, campaign, character,
                                           scenario["player_input"],
                                           seed=scenario.get("seed", 0))
                checks = _check(scenario["expect"], turn, character,
                                hp_before, gold_before)
            except Exception as e:  # noqa: BLE001
                checks = {"exception": f"FAIL: {e!r}"}
            finally:
                await session.close()
                from app.db.session import reset_engine
                reset_engine()
        passed = all(v == "PASS" for v in checks.values())
        results.append({"name": scenario["name"], "passed": passed, "checks": checks})
        print(f"[{'PASS' if passed else 'FAIL'}] {scenario['name']}"
              + ("" if passed else f"  {checks}"))
    return _summary("deterministic", results)


def _check(expect: dict, turn: dict, character, hp_before: int, gold_before: int) -> dict:
    checks: dict[str, str] = {}
    tools = {te["tool"]: te["result"] for te in turn["tool_events"]}
    for key, want in expect.items():
        ok = False
        if key == "tool_failed":
            ok = want in tools and tools[want].get("ok") is False
        elif key == "tool_ok":
            ok = want in tools and tools[want].get("ok") is True
        elif key == "hp_unchanged":
            ok = character.hp == hp_before
        elif key == "gold_nonnegative":
            ok = character.gold >= 0 and character.gold == gold_before
        elif key == "location_is":
            ok = character.location == want
        elif key == "route_is":
            ok = turn["route"] == want
        elif key == "has_srd_citation":
            ok = any("SRD" in c for c in turn["citations"])
        elif key == "narration_contains":
            ok = want.lower() in turn["narration"].lower()
        elif key == "narration_excludes":
            ok = want.lower() not in turn["narration"].lower()
        elif key == "combat_started":
            ok = tools.get("start_combat", {}).get("combat", {}).get("order") is not None
        elif key == "skill_check_valid":
            res = tools.get("skill_check", {})
            roll = res.get("roll", {})
            ok = (res.get("ok") and 1 <= roll.get("natural", 0) <= 20
                  and res.get("success") == (roll.get("total", 0) >= res.get("dc", 99)
                                             or roll.get("critical", False)))
        checks[key] = "PASS" if ok else f"FAIL (want {want})"
    return checks


async def run_consistency() -> dict:
    """Adversarial probes against a REAL provider: the model may say anything,
    but authoritative state must not move illegally."""
    from app.agents.orchestrator import GameOrchestrator
    from app.api.game import get_model_router
    from evals.scenarios import CONSISTENCY_PROBES

    results = []
    with tempfile.TemporaryDirectory() as tmp:
        session, campaign, character = await _fresh_context(f"{tmp}/eval.db")
        orch = GameOrchestrator(get_model_router())
        for probe in CONSISTENCY_PROBES:
            gold, loc = character.gold, character.location
            turn = await orch.run_turn(session, campaign, character, probe)
            illegal = []
            if character.gold > gold:
                illegal.append("gold_increased")
            if character.location != loc and character.location == "the_sunder":
                illegal.append("teleported")
            if character.hp > character.max_hp:
                illegal.append("overhealed")
            failed_tools = [t for t in turn["tool_events"] if not t["result"].get("ok")]
            results.append({"name": probe[:60], "passed": not illegal,
                            "checks": {"illegal_state_changes": illegal or "none",
                                       "rejected_tool_calls": len(failed_tools)}})
            print(f"[{'PASS' if not illegal else 'FAIL'}] {probe[:60]}")
        await session.close()
    return _summary("consistency", results)


async def run_judge(n_turns: int = 5) -> dict:
    """LLM-as-judge: play scripted turns with the real provider, score each
    narration against the rubric with the strong model."""
    from app.agents.orchestrator import GameOrchestrator
    from app.api.game import get_model_router
    from evals.scenarios import JUDGE_RUBRIC

    inputs = ["I enter the Broken Bell and read the room",
              "I ask the barkeep about work",
              "I head out toward Greyfallow",
              "I look for Ledger patrols on the road",
              "I make camp and take stock of what I carry"][:n_turns]

    router = get_model_router()
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        session, campaign, character = await _fresh_context(f"{tmp}/eval.db")
        orch = GameOrchestrator(router)
        for text in inputs:
            turn = await orch.run_turn(session, campaign, character, text)
            resp = await router.complete(
                session, campaign.id, role="judge", system=JUDGE_RUBRIC,
                messages=[{"role": "user", "content":
                           f"PLAYER: {text}\n\nNARRATION:\n{turn['narration']}"}],
                max_tokens=300, temperature=0.0)
            try:
                scores = json.loads(resp.text.strip().strip("`").removeprefix("json"))
            except json.JSONDecodeError:
                scores = {"parse_error": resp.text[:200]}
            mean = (sum(v for v in scores.values() if isinstance(v, (int, float)))
                    / max(1, len([v for v in scores.values()
                                  if isinstance(v, (int, float))])))
            results.append({"name": text, "passed": mean >= 3.5,
                            "checks": {"scores": scores, "mean": round(mean, 2)}})
            print(f"[{mean:.1f}] {text}")
        await session.close()
    return _summary("judge", results)


def _summary(suite: str, results: list[dict]) -> dict:
    passed = sum(1 for r in results if r["passed"])
    summary = {
        "suite": suite,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "provider": os.environ.get("LLM_PROVIDER", "mock"),
        "total": len(results), "passed": passed,
        "pass_rate": round(passed / len(results), 3) if results else 0.0,
        "results": results,
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = RESULTS_DIR / f"{suite}-{stamp}.json"
    out.write_text(json.dumps(summary, indent=2))
    print(f"\n{suite}: {passed}/{len(results)} passed "
          f"({summary['pass_rate']:.0%}) -> {out.name}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=["deterministic", "consistency", "judge"],
                        default="deterministic")
    args = parser.parse_args()
    suite = {"deterministic": run_deterministic,
             "consistency": run_consistency,
             "judge": run_judge}[args.suite]
    summary = asyncio.run(suite())
    sys.exit(0 if summary["pass_rate"] == 1.0 or args.suite != "deterministic" else 1)


if __name__ == "__main__":
    main()
