"""Embedding providers.

'local' is a deterministic feature-hashing embedder (character n-grams +
word hashing, L2-normalized). It is NOT semantically deep, but it is free,
offline, reproducible — good enough for keyword-adjacent retrieval, and it
lets tests/CI/the demo run with no API keys. 'openai' can be swapped in
via config for production-quality vectors.
"""
from __future__ import annotations

import hashlib
import math
import re

from app.config import get_settings

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _hash_idx(token: str, dim: int) -> tuple[int, float]:
    h = hashlib.md5(token.encode()).digest()
    idx = int.from_bytes(h[:4], "little") % dim
    sign = 1.0 if h[4] % 2 == 0 else -1.0
    return idx, sign


def local_embed(text: str, dim: int | None = None) -> list[float]:
    dim = dim or get_settings().embedding_dim
    vec = [0.0] * dim
    tokens = _TOKEN_RE.findall(text.lower())
    grams = list(tokens)
    for tok in tokens:  # char trigrams for fuzziness
        padded = f"#{tok}#"
        grams.extend(padded[i:i + 3] for i in range(len(padded) - 2))
    for g in grams:
        idx, sign = _hash_idx(g, dim)
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


async def embed(text: str) -> list[float]:
    settings = get_settings()
    if settings.embedding_provider == "local":
        return local_embed(text)
    if settings.embedding_provider == "openai":
        import httpx

        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://api.openai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json={"model": "text-embedding-3-small", "input": text[:8000]},
                timeout=30,
            )
            r.raise_for_status()
            return r.json()["data"][0]["embedding"]
    raise ValueError(f"Unknown embedding provider: {settings.embedding_provider}")


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True))  # inputs are L2-normalized
