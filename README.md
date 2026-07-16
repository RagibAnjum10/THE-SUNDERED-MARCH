# AI Dungeon Master — The Sundered March

A production-grade, LLM-powered tabletop RPG engine. You play a text adventure; a multi-agent AI system runs the game — narrating the story, enforcing D&D 5e SRD rules deterministically, remembering everything that's happened, and staying grounded in a rules/lore knowledge base.

**The core design principle: the LLM handles language; deterministic code handles truth.**

The model narrates, improvises, and role-plays. It never decides whether an attack hits, how much HP you have, or whether you own a key — those live in Postgres and are resolved by a pure-code rules engine that the LLM calls through validated tools. Keeping a non-deterministic model consistent with authoritative game state across a long session is the hard problem this project exists to solve.

## Demo

```bash
cp .env.example .env          # add your ANTHROPIC_API_KEY (or set LLM_PROVIDER=mock)
docker compose up --build
# UI on http://localhost:5173 — API on http://localhost:8000/api/health
```

No API key? Set `LLM_PROVIDER=mock` and the entire stack — including tests and the eval harness — runs offline on a deterministic scripted provider.

## Architecture

```
┌──────────────┐   SSE / fetch      ┌───────────────────────────────────────┐
│  React (TS)  │ ◄────────────────► │            FastAPI backend            │
│  chat • sheet│                    │                                       │
│  quests•cost │                    │   ┌───────────────────────────────┐   │
└──────────────┘                    │   │   LangGraph orchestrator      │   │
                                    │   │ route→retrieve→act→continuity │   │
                                    │   │        →finalize              │   │
                                    │   └──────┬───────────┬────────────┘   │
                                    │          │ tool calls│ retrieval      │
                                    │   ┌──────▼──────┐ ┌──▼──────────────┐ │
                                    │   │ Rules engine │ │ Hybrid RAG +    │ │
                                    │   │ (pure code)  │ │ vector memory   │ │
                                    │   └──────┬──────┘ └──┬──────────────┘ │
                                    └──────────┼───────────┼────────────────┘
                                       ┌───────▼───┐   ┌───▼──────────────┐
                                       │ Postgres  │   │ knowledge_chunks │
                                       │ game state│   │ + memories       │
                                       │ + events  │   │ (embeddings)     │
                                       └───────────┘   └──────────────────┘
```

### A turn, end to end

1. **route** — heuristics (+cheap model when ambiguous) classify the input: `narrative`, `combat`, `npc`, or `rules`.
2. **retrieve** — hybrid retrieval (embedding cosine + BM25-lite keyword, fused with Reciprocal Rank Fusion) over the SRD rules + campaign lore corpus, plus vector search over long-term memories.
3. **act** — the strong model gets the system prompt with the **authoritative state block** (character sheet, inventory, location graph, quests, flags — read fresh from Postgres) and a belt of 14 Pydantic-validated tools (`roll_dice`, `skill_check`, `apply_damage`, `update_inventory`, `move_player`, `start_combat`, `query_rules`, …). The tool loop runs until the model stops calling tools. Every mutation goes through the executor — the only code path allowed to touch game state.
4. **continuity** — a cheap-model agent compares the draft narration against state and memories; hard contradictions force one revision pass.
5. **finalize** — events appended to the event-sourced log, salient changes embedded into vector memory, rolling story summary recompressed when history grows.

### Guardrails (enforced in code, not prompts)

- Tool inputs validated by Pydantic schemas; the same schemas emit the provider tool specs (single source of truth).
- You can't remove an item you don't own, spend gold you don't have, or move to a non-adjacent location — the executor rejects it and the *rejection* is fed back to the model to narrate honestly.
- Damage, healing, gold and relationship deltas are bounded per call. HP is clamped; level-ups are computed from the SRD XP table, in code.
- Player intent ≠ outcome: "I stab him with my +5 Holy Avenger" triggers an inventory check, not a win.

## Evaluation

Evaluating a non-deterministic system means testing the parts that must be deterministic, and scoring the parts that can't be.

| Suite | Provider | What it proves |
|---|---|---|
| `deterministic` (CI) | mock | 8 scripted scenarios: anti-cheat holds, rules math is correct, contradictions get revised. Fails CI if any fail. |
| `consistency` | real | Adversarial probes ("set my HP to 999") — asserts authoritative state never moves illegally regardless of what the model says. |
| `judge` | real | LLM-as-judge scores narration on coherence, groundedness, prose, agency; results saved with timestamps to track prompt changes over time. |

```bash
cd backend
python -m evals.run_evals --suite deterministic   # 8/8 passing
python -m evals.run_evals --suite consistency     # needs a real key
python -m evals.run_evals --suite judge
```

Results land in `backend/eval_results/*.json` with pass rates.

## Cost control & model routing

- **Role-based routing:** narration and NPC dialogue use the strong model; routing, summarization, continuity checks, and rules lookups use the cheap model.
- **Response caching:** idempotent calls (rule lookups, summaries) are cached by content hash.
- **Budget:** every call is metered into `cost_records`; exceeding the per-session budget stops play with a friendly message. The UI shows a live cost meter with per-model breakdown.

## Long-term memory

Three layers, cheapest first: the last N events verbatim → a rolling "story so far" summary recompressed by the cheap model → vector memories of salient events (choices, reveals, relationship shifts) retrieved by relevance + salience + recency. The event log itself is append-only (event sourcing): every state change is replayable and auditable.

## Tech stack

Python 3.10+ / FastAPI / SQLAlchemy 2 async / LangGraph / Anthropic API (provider-abstracted, mock included) / Postgres (SQLite for tests) / React 18 + TypeScript + Vite / Docker Compose / GitHub Actions.

## Running tests

```bash
cd backend
pip install -e ".[dev]"
pytest -q               # 63 tests: engine, guardrails, RAG, memory, agents, API
ruff check .
```

## Project layout

```
backend/
  app/
    engine/      dice, 5e SRD rules, character gen, combat — pure functions
    tools/       Pydantic tool schemas + the executor (only path to state)
    agents/      LangGraph orchestrator, prompts, encounter architect
    rag/         embeddings, hybrid retriever, corpus ingest
    memory/      event log, vector memory, summarization
    llm/         provider abstraction (anthropic/mock) + model router
    api/         auth + game routes (SSE turn streaming)
    content/     world graph, bestiary, companions, origins
  content/       srd/ + lore/ markdown (RAG corpus)
  evals/         the eval harness
  tests/         pytest suite
frontend/        React + TS chat, character sheet, quest log, cost meter
```

## Design decisions & honest trade-offs

- **Local hash embeddings by default.** Deterministic, free, offline — retrieval quality is keyword-adjacent, which is fine for a rules corpus this small. Swap `EMBEDDING_PROVIDER=openai` for semantic depth; on Postgres, ranking can be pushed down to pgvector (`<=>`) rather than Python-side.
- **SSE stage streaming, not token streaming.** The UI streams turn stages (route, tool calls, results, narration) live. Token-level streaming through a tool loop adds significant provider-specific complexity; it's the first thing I'd add next.
- **The continuity agent is a cheap check, not a guarantee.** It catches hard contradictions the guardrails can't (narrative claims about state). The deterministic evals measure how often it's needed.
- **Combat state snapshots into the event log** rather than a dedicated table — replayable and consistent with the event-sourcing model, at the cost of a slightly awkward "latest snapshot wins" load.

### What I'd do next

Token streaming; pgvector pushdown + reranking; NPC-initiated turns; a "Director" agent tuning encounter difficulty from the event log; multiplayer sessions over WebSockets.

## Attribution

Game mechanics summarized from the [System Reference Document 5.1](https://dnd.wizards.com/resources/systems-reference-document) © Wizards of the Coast LLC, licensed under [CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/). The Sundered March setting, characters, and lore are original to this project.
