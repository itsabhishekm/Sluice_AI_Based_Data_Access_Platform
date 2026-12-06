"""Where the monitoring vectors live (collusion design 4.4 and 6.5): in Qdrant, and nowhere else.

Three collections: `near_copy` (embeddings of rejected requests, 30-day expiry), `session_intents` (one embedding per closed session's
intent summary) and `user_profiles` (one embedding per approved request: only the purpose the researcher described). Postgres holds no embeddings. When Qdrant is not configured or is down, capture and the near-copy check log a warning and
do nothing, so a vector-store outage never fails a request. Only embeddings and ids are stored, never the request text.

Call `configure_from_env(env)` once at start-up (the API and the worker do it from SLUICE_QDRANT_URL); with no URL the vector features are off.
"""
import uuid
from datetime import datetime, timedelta

import httpx
from sluice_core.logs import get_logger

log = get_logger("vectors")


class QdrantIndex:
    def __init__(self, url: str, collection: str = "near_copy", api_key: str | None = None, client: httpx.Client | None = None):
        self.url, self.collection = url.rstrip("/"), collection
        self.client = client or httpx.Client(timeout=5.0)
        self.headers = {"api-key": api_key} if api_key else {}
        self._ready = False

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        r = self.client.request(method, f"{self.url}{path}", headers=self.headers, json=body)
        r.raise_for_status()
        return r.json() if r.content else {}

    def _ensure(self, dim: int) -> None:
        if self._ready:
            return
        r = self.client.get(f"{self.url}/collections/{self.collection}", headers=self.headers)
        if r.status_code == 404:
            self._call("PUT", f"/collections/{self.collection}", {"vectors": {"size": dim, "distance": "Cosine"}})
            log.db("qdrant collection created", collection=self.collection, dim=dim)
        else:
            r.raise_for_status()
        self._ready = True

    def add(self, user_id, session_id, layer: str, vector: list[float], model: str, at: datetime) -> None:
        self._ensure(len(vector))
        self._call("PUT", f"/collections/{self.collection}/points?wait=true", {"points": [{
            "id": str(uuid.uuid4()), "vector": vector,
            "payload": {"user_id": str(user_id), "session_id": str(session_id) if session_id else None, "layer": layer, "model": model, "at": at.timestamp()}}]})

    def vector(self, point_id: str) -> tuple[list[float], str] | None:
        """One stored point's vector and the embedding model that made it, or None when there is no such point."""
        out = self._call("POST", f"/collections/{self.collection}/points", {"ids": [point_id], "with_vector": True, "with_payload": True})
        hit = (out.get("result") or [None])[0]
        return None if hit is None else ([float(x) for x in hit["vector"]], hit.get("payload", {}).get("model", ""))

    def search(self, user_id, vector: list[float], model: str, since: datetime, until: datetime, threshold: float, limit: int = 20) -> list[dict]:
        """Requests from other accounts, same embedding model, inside the window, with cosine >= threshold."""
        self._ensure(len(vector))
        out = self._call("POST", f"/collections/{self.collection}/points/search", {
            "vector": vector, "limit": limit, "with_payload": True, "score_threshold": threshold,
            "filter": {"must": [{"key": "model", "match": {"value": model}}, {"key": "at", "range": {"gt": since.timestamp(), "lte": until.timestamp()}}],
                       "must_not": [{"key": "user_id", "match": {"value": str(user_id)}}]}})
        return [{"owner": uuid.UUID(h["payload"]["user_id"]), "layer": h["payload"]["layer"], "similarity": float(h["score"]),
                 "at": datetime.fromtimestamp(h["payload"]["at"], tz=until.tzinfo)} for h in out.get("result", [])]

    def expire(self, before: datetime) -> None:
        self._call("POST", f"/collections/{self.collection}/points/delete?wait=true",
                   {"filter": {"must": [{"key": "at", "range": {"lt": before.timestamp()}}]}})


class IntentIndex(QdrantIndex):
    """One point per closed session: the embedding of its intent summary. The point id is derived from the session id, so a replay overwrites."""

    def __init__(self, url: str, collection: str = "session_intents", api_key: str | None = None, client: httpx.Client | None = None):
        super().__init__(url, collection, api_key, client)

    @staticmethod
    def point_id(session_id) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"sluice:session-intent:{session_id}"))

    def put(self, session_id, user_id, vector: list[float], model: str, at: datetime) -> None:
        self._ensure(len(vector))
        self._call("PUT", f"/collections/{self.collection}/points?wait=true", {"points": [{
            "id": self.point_id(session_id), "vector": vector,
            "payload": {"user_id": str(user_id), "session_id": str(session_id), "model": model, "at": at.timestamp()}}]})


class ProfileIndex(QdrantIndex):
    """One point per approved access request: the embedding of the purpose the researcher described on the form, and nothing else.
    The point id comes from the request id, so a replay overwrites. The profile row in Postgres keeps only a reference to it."""

    def __init__(self, url: str, collection: str = "user_profiles", api_key: str | None = None, client: httpx.Client | None = None):
        super().__init__(url, collection, api_key, client)

    @staticmethod
    def point_id(request_id) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"sluice:user-profile:{request_id}"))

    def put(self, request_id, user_id, vector: list[float], model: str, at: datetime) -> str:
        self._ensure(len(vector))
        pid = self.point_id(request_id)
        self._call("PUT", f"/collections/{self.collection}/points?wait=true", {"points": [{
            "id": pid, "vector": vector,
            "payload": {"user_id": str(user_id), "request_id": str(request_id), "model": model, "at": at.timestamp()}}]})
        return pid


_index: QdrantIndex | None = None
_intents: IntentIndex | None = None
_profiles: ProfileIndex | None = None


def configure(index: QdrantIndex | None, intents: IntentIndex | None = None, profiles: ProfileIndex | None = None) -> None:
    global _index, _intents, _profiles
    _index, _intents, _profiles = index, intents, profiles
    log.step("embedding vector store", store="qdrant" if index or intents or profiles else "off (SLUICE_QDRANT_URL is not set)")


def configure_from_env(env: dict) -> QdrantIndex | None:
    url, key = env.get("SLUICE_QDRANT_URL"), env.get("SLUICE_QDRANT_API_KEY")
    idx = QdrantIndex(url, env.get("SLUICE_QDRANT_NEAR_COPY_COLLECTION", "near_copy"), key) if url else None
    intents = IntentIndex(url, env.get("SLUICE_QDRANT_INTENT_COLLECTION", "session_intents"), key) if url else None
    profiles = ProfileIndex(url, env.get("SLUICE_QDRANT_PROFILE_COLLECTION", "user_profiles"), key) if url else None
    configure(idx, intents, profiles)
    return idx


def current() -> QdrantIndex | None:
    return _index


def current_intents() -> IntentIndex | None:
    return _intents


def current_profiles() -> ProfileIndex | None:
    return _profiles


def window(now: datetime) -> tuple[datetime, datetime]:
    return now - timedelta(hours=24), now
