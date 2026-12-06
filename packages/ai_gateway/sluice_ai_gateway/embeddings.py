"""Text to vectors. The same two ways in, as for chat models: the LiteLLM gateway in production, a local stand-in otherwise.

HashingEmbedder is deterministic and needs no model. It matches on shared words and word pairs, not on meaning, so it
catches near-copies (which is what rule C1 looks for) but not paraphrases. Use the gateway embedder when meaning matters.
"""
import hashlib
import math
import re
from typing import Protocol

import httpx
from sluice_core.errors import SluiceError


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    def __init__(self, dim: int = 256):
        self.dim, self.model = dim, f"hashing-{dim}"

    def _one(self, text: str) -> list[float]:
        words = re.findall(r"[a-z0-9]+", text.lower())
        feats = words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
        v = [0.0] * self.dim
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        n = math.sqrt(sum(x * x for x in v))
        return [x / n for x in v] if n else v

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]


class GatewayEmbedder:
    """Calls the gateway's OpenAI-style /embeddings endpoint with a route name (default 'embedding')."""

    def __init__(self, base_url: str, api_key: str, route: str = "embedding", timeout: float = 30.0, client: httpx.Client | None = None):
        self.base_url, self.api_key, self.model = base_url.rstrip("/"), api_key, route
        self.client = client or httpx.Client(timeout=timeout)

    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            r = self.client.post(f"{self.base_url}/embeddings", headers={"Authorization": f"Bearer {self.api_key}"},
                                 json={"model": self.model, "input": texts})
            r.raise_for_status()
            rows = sorted(r.json()["data"], key=lambda d: d["index"])
            out = [[float(x) for x in d["embedding"]] for d in rows]
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            raise SluiceError("upstream_unavailable", "the embedding service could not serve this call",
                           {"route": self.model, "reason": type(e).__name__}) from e
        if len(out) != len(texts):
            raise SluiceError("upstream_unavailable", "the embedding service returned the wrong number of vectors", {"route": self.model})
        return out


def embedder_from_env(env: dict) -> Embedder:
    url, key = env.get("SLUICE_LLM_GATEWAY_URL"), env.get("SLUICE_LLM_GATEWAY_KEY")
    if url and key:
        return GatewayEmbedder(url, key, env.get("SLUICE_EMBEDDING_ROUTE", "embedding"))
    return HashingEmbedder()
