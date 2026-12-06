"""Catalog retrieval for the visitor assistant, which only depends on `search(question, k)`.

KeywordCatalogSearch needs nothing. QdrantCatalogSearch ranks by meaning and falls back to the keyword search whenever Qdrant or
the embedding service fails, so a vector-store outage never takes the visitor chat down. Both only ever see entries built from
catalog.* (names and descriptions), so no data value can reach a visitor.
"""
import re
import time
import uuid
from dataclasses import dataclass

import httpx
from sluice_core.logs import get_logger

log = get_logger("retrieval")
_NS = uuid.UUID("6f1d0c3e-7a58-4b53-9d0e-0a6b1d6b7c11")   # fixed, so the same entry always gets the same point id


@dataclass(frozen=True)
class RetrievedChunk:
    type: str      # table | column | view
    id: str
    label: str
    text: str
    score: float


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", s.lower()) if len(t) > 2}


class KeywordCatalogSearch:
    def __init__(self, entries: list[dict]):
        """entries: [{type, id, label, text}] built from catalog.* only, so no data value can be in it."""
        self.entries = entries

    def search(self, question: str, k: int = 5) -> tuple[list[RetrievedChunk], float]:
        q = _tokens(question)
        if not q:
            return [], 0.0
        scored = []
        for e in self.entries:
            t = _tokens(f"{e['label']} {e['text']}")
            overlap = len(q & t) / len(q)
            if overlap:
                scored.append(RetrievedChunk(e["type"], e["id"], e["label"], e["text"], round(overlap, 3)))
        scored.sort(key=lambda c: -c.score)
        top = scored[:k]
        return top, (top[0].score if top else 0.0)


def point_id(entry: dict) -> str:
    return str(uuid.uuid5(_NS, f"{entry['type']}:{entry['id']}"))


class QdrantCatalogSearch:
    """`embedder.embed(list[str]) -> list[list[float]]`, `embedder.model`. `fallback` is used when anything below fails."""

    def __init__(self, url: str, collection: str, embedder, fallback: KeywordCatalogSearch, api_key: str | None = None,
                 client: httpx.Client | None = None, min_score: float = 0.2):
        self.url, self.collection, self.embedder, self.fallback, self.min_score = url.rstrip("/"), collection, embedder, fallback, min_score
        self.client = client or httpx.Client(timeout=5.0)
        self.headers = {"api-key": api_key} if api_key else {}

    def search(self, question: str, k: int = 5) -> tuple[list[RetrievedChunk], float]:
        t0 = time.perf_counter()
        try:
            vec = self.embedder.embed([question])[0]
            t1 = time.perf_counter()
            r = self.client.post(f"{self.url}/collections/{self.collection}/points/search", headers=self.headers,
                                 json={"vector": vec, "limit": k, "with_payload": True, "score_threshold": self.min_score})
            r.raise_for_status()
            chunks = []
            for hit in r.json()["result"]:
                p = hit["payload"]
                chunks.append(RetrievedChunk(p["type"], p["id"], p["label"], p["text"], round(max(0.0, min(1.0, float(hit["score"]))), 3)))
        except Exception as e:  # noqa: BLE001 - any failure means "use the keyword search", never "fail the visitor"
            log.warn("vector search failed; using keyword search", error=type(e).__name__, reason=str(e)[:100], ms=round((time.perf_counter() - t0) * 1000))
            return self.fallback.search(question, k)
        chunks.sort(key=lambda c: -c.score)
        log.tool("qdrant", "vector search done", hits=len(chunks), top_score=(chunks[0].score if chunks else 0.0), threshold=self.min_score,
                 embed_ms=round((t1 - t0) * 1000), search_ms=round((time.perf_counter() - t1) * 1000))
        return chunks, (chunks[0].score if chunks else 0.0)


def index_catalog(url: str, collection: str, embedder, entries: list[dict], api_key: str | None = None,
                  client: httpx.Client | None = None, batch: int = 64) -> int:
    """Create the collection if it is missing and upsert one point per entry. Safe to run again: ids are stable."""
    client = client or httpx.Client(timeout=30.0)
    headers = {"api-key": api_key} if api_key else {}
    base = url.rstrip("/")
    if not entries:
        return 0
    vectors = []
    for i in range(0, len(entries), batch):
        vectors += embedder.embed([f"{e['label']}. {e['text']}" for e in entries[i:i + batch]])
    if client.get(f"{base}/collections/{collection}", headers=headers).status_code == 404:
        client.put(f"{base}/collections/{collection}", headers=headers,
                   json={"vectors": {"size": len(vectors[0]), "distance": "Cosine"}}).raise_for_status()
    for i in range(0, len(entries), batch):
        pts = [{"id": point_id(e), "vector": v, "payload": {k: e[k] for k in ("type", "id", "label", "text")}}
               for e, v in zip(entries[i:i + batch], vectors[i:i + batch], strict=True)]
        client.put(f"{base}/collections/{collection}/points?wait=true", headers=headers, json={"points": pts}).raise_for_status()
    return len(entries)


def is_listing(question: str) -> bool:
    """A question about what the platform holds as a whole, not about one table."""
    q = question.lower()
    words = set(re.findall(r"[a-z]+", q))
    return bool(words & {"database", "databases", "table", "tables", "dataset", "datasets", "schema", "catalog"}) or \
        bool(re.search(r"\b(what|which)\b.*\b(data|hold|have|available|contain|exist)", q)) or "what is in" in q


class CatalogSearch:
    """The visitor assistant's search. Entries are reloaded from the catalog every `ttl` seconds, so a new table shows up without a
    restart. A question about the catalog as a whole gets the overview entry first, with full confidence. Meaning-based search is
    used when configured; the keyword search answers when it fails or finds nothing."""

    def __init__(self, loader, vector: "QdrantCatalogSearch | None" = None, ttl: float = 60.0, clock=None):
        import time  # noqa: PLC0415
        self.loader, self.vector, self.ttl, self.clock = loader, vector, ttl, clock or time.monotonic
        self._entries: list[dict] = []
        self._loaded = -1e18
        self._keyword = KeywordCatalogSearch([])

    def _fresh(self) -> list[dict]:
        if self.clock() - self._loaded > self.ttl:
            try:
                with log.timed("catalog reload"):
                    self._entries = self.loader()
                log.db("catalog entries loaded", entries=len(self._entries), vector_search=self.vector is not None)
                self._keyword = KeywordCatalogSearch(self._entries)
                if self.vector:
                    self.vector.fallback = self._keyword
            except Exception as e:  # noqa: BLE001 - keep serving the last good catalog
                log.warn("catalog reload failed; using the previous entries", error=type(e).__name__, reason=str(e)[:100])
            self._loaded = self.clock()
        return self._entries

    def search(self, question: str, k: int = 5) -> tuple[list[RetrievedChunk], float]:
        entries = self._fresh()
        mode = "vector" if self.vector else "keyword"
        chunks, conf = (self.vector or self._keyword).search(question, k)
        if not chunks and self.vector:
            log.step("vector search found nothing; trying keyword search")
            mode = "keyword (fallback)"
            chunks, conf = self._keyword.search(question, k)
        listing = is_listing(question)
        log.step("catalog search", mode=mode, question_chars=len(question), listing_question=listing, hits=len(chunks), confidence=round(conf, 2),
                 types=sorted({c.type for c in chunks}))
        if listing:
            ov = next((e for e in entries if e["id"] == "overview"), None)
            if ov:
                rest = [c for c in chunks if c.id != "overview"][: k - 1]
                return [RetrievedChunk(ov["type"], ov["id"], ov["label"], ov["text"], 1.0), *rest], 1.0
        return chunks, conf
