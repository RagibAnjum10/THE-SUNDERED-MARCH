# Architecture notes

## The one decision that matters

**The LLM handles language; deterministic code handles truth.** Everything else in the repo is a consequence of that split:

- Authoritative state lives in Postgres (`characters`, `inventory_items`, `world_flags`, `quests`, `npcs`, `events`). The model never "remembers" state — it *reads* a freshly built AUTHORITATIVE STATE block every turn and *writes* only through tools.
- The tool executor (`app/tools/executor.py`) is the single mutation path. Pydantic schemas validate inputs; game-logic checks (ownership, adjacency, bounds) validate intent. Rejections are structured and fed back to the model, which narrates the failure instead of granting the outcome.
- The rules engine (`app/engine/`) is pure functions over plain data — trivially unit-testable, seedable for reproducibility. 5e SRD math (modifiers, proficiency, advantage, crits doubling dice not modifiers, XP thresholds) is implemented from the SRD tables.

## Turn graph (LangGraph)

`route → retrieve → act → continuity → finalize`, compiled as a LangGraph `StateGraph`. Nodes are plain async functions over a dict state, so the same pipeline runs sequentially if langgraph isn't installed — the graph is topology, not logic. Hand-offs:

- **route** decides which specialist acts (Narrator, NPC agent with personality/relationship context, rules-answerer) and whether the Encounter Architect should pre-design a fight.
- **continuity** is deliberately a *cheap* model: it only has to detect hard contradictions, not write prose. One revision pass max — a second failure would indicate a guardrail gap, which is what the eval suite is for.

## Why event sourcing

The `events` table is append-only: player actions, narrations, every tool call with input and result, and combat snapshots. This gives replayability/auditability, a natural source for history reconstruction and summarization, and made the "combat state" persistence problem disappear (latest snapshot wins).

## Context management

Long campaigns can't fit the window. Layers: (1) last N events verbatim; (2) rolling summary owned by the campaign row, recompressed by the cheap model past a threshold; (3) vector memories with salience + recency weighting for old-but-relevant facts. Retrieval, not context length, is the scaling axis.

## Failure modes considered

- Model hallucinates an item/outcome → executor rejects; failed result returned to the loop; continuity agent as backstop.
- Model loops on tools → `MAX_TOOL_ITERATIONS` cap with a graceful in-fiction fallback line.
- Budget blowout → per-call metering, hard stop with `budget_exceeded` SSE event.
- Provider outage/testing → `LLM_PROVIDER=mock` runs the full stack deterministically.
