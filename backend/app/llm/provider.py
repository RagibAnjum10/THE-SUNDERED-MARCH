"""Provider-agnostic LLM layer.

`LLMResponse` normalizes text + tool calls + token usage across providers.
The mock provider makes the whole stack runnable and testable with zero
API keys — CI and the eval harness run on it.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    stop_reason: str = "end_turn"
    raw_content: list = field(default_factory=list)  # provider-native blocks for tool loops


class LLMProvider(ABC):
    @abstractmethod
    async def complete(
        self,
        model: str,
        system: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.8,
    ) -> LLMResponse: ...


class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: str):
        from anthropic import AsyncAnthropic

        self.client = AsyncAnthropic(api_key=api_key)

    async def complete(self, model, system, messages, tools=None, max_tokens=1024,
                       temperature=0.8) -> LLMResponse:
        kwargs: dict = {
            "model": model,
            "system": system,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools:
            kwargs["tools"] = tools
        msg = await self.client.messages.create(**kwargs)

        text_parts, calls, raw = [], [], []
        for block in msg.content:
            raw.append(block.model_dump())
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(id=block.id, name=block.name, input=block.input))
        return LLMResponse(
            text="\n".join(text_parts),
            tool_calls=calls,
            input_tokens=msg.usage.input_tokens,
            output_tokens=msg.usage.output_tokens,
            model=model,
            stop_reason=msg.stop_reason or "end_turn",
            raw_content=raw,
        )


class MockProvider(LLMProvider):
    """Deterministic scripted provider for tests/evals/offline demo.

    Behavior: if `script` steps were queued, pop them; otherwise emit a
    canned narration. Each script step is either {'text': ...} or
    {'tool': name, 'input': {...}} .
    """

    def __init__(self):
        self.script: list[dict] = []
        self.calls: list[dict] = []
        self._counter = 0

    def queue(self, *steps: dict) -> None:
        self.script.extend(steps)

    async def complete(self, model, system, messages, tools=None, max_tokens=1024,
                       temperature=0.8) -> LLMResponse:
        self.calls.append({"model": model, "system": system, "messages": messages,
                           "tools": [t["name"] for t in (tools or [])]})
        approx_in = sum(len(str(m.get("content", ""))) for m in messages) // 4

        if self.script:
            step = self.script.pop(0)
            if "tool" in step:
                self._counter += 1
                tc = ToolCall(id=f"mock_{self._counter}", name=step["tool"],
                              input=step.get("input", {}))
                return LLMResponse(text=step.get("text", ""), tool_calls=[tc],
                                   input_tokens=approx_in, output_tokens=40,
                                   model="mock", stop_reason="tool_use",
                                   raw_content=[{"type": "tool_use", "id": tc.id,
                                                 "name": tc.name, "input": tc.input}])
            return LLMResponse(text=step["text"], input_tokens=approx_in,
                               output_tokens=len(step["text"]) // 4, model="mock")

        text = ("The mist parts. Greyfallow's gate lanterns gutter in the wind as "
                "you weigh your next move.")
        return LLMResponse(text=text, input_tokens=approx_in,
                           output_tokens=len(text) // 4, model="mock")


def make_provider(name: str, settings) -> LLMProvider:
    if name == "anthropic":
        return AnthropicProvider(settings.anthropic_api_key)
    if name == "mock":
        return MockProvider()
    raise ValueError(f"Unknown LLM provider: {name}")
