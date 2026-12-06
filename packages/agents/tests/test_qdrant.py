import httpx
from sluice_agents import KeywordCatalogSearch, QdrantCatalogSearch, index_catalog
from sluice_agents.retrieval import point_id
from sluice_ai_gateway import HashingEmbedder

ENTRIES = [{"type": "table", "id": "t1", "label": "samples", "text": "Influenza surveillance samples by species"},
           {"type": "table", "id": "t2", "label": "wastewater", "text": "Norovirus wastewater sequencing results"}]


class FakeQdrant:
    """Just enough of the Qdrant REST API: create collection, upsert points, cosine search."""

    def __init__(self):
        self.collections, self.calls = {}, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        import json
        path, body = req.url.path, (json.loads(req.content) if req.content else {})
        self.calls.append((req.method, path))
        parts = path.strip("/").split("/")
        name = parts[1]
        if req.method == "GET":
            return httpx.Response(200 if name in self.collections else 404, json={})
        if req.method == "PUT" and len(parts) == 2:
            self.collections[name] = {"size": body["vectors"]["size"], "points": {}}
            return httpx.Response(200, json={})
        if req.method == "PUT":
            for p in body["points"]:
                self.collections[name]["points"][p["id"]] = p
            return httpx.Response(200, json={})
        if name not in self.collections:
            return httpx.Response(404, json={})
        v = body["vector"]
        hits = sorted(({"id": p["id"], "payload": p["payload"], "score": sum(a * b for a, b in zip(v, p["vector"], strict=True))}
                       for p in self.collections[name]["points"].values()), key=lambda h: -h["score"])
        return httpx.Response(200, json={"result": [h for h in hits if h["score"] >= body.get("score_threshold", 0)][: body["limit"]]})


def build():
    fake = FakeQdrant()
    client = httpx.Client(transport=httpx.MockTransport(fake))
    emb = HashingEmbedder()
    return fake, client, emb


def test_index_then_search_ranks_by_the_vector_store_and_is_repeatable():
    fake, client, emb = build()
    assert index_catalog("http://q", "catalog", emb, ENTRIES, client=client) == 2
    assert index_catalog("http://q", "catalog", emb, ENTRIES, client=client) == 2           # again: same ids, no duplicates
    assert len(fake.collections["catalog"]["points"]) == 2 and point_id(ENTRIES[0]) in fake.collections["catalog"]["points"]
    s = QdrantCatalogSearch("http://q", "catalog", emb, KeywordCatalogSearch([]), client=client)
    chunks, top = s.search("influenza samples species")
    assert chunks[0].label == "samples" and 0 < top <= 1 and chunks[0].id == "t1"


def test_payload_holds_only_catalog_text():
    fake, client, emb = build()
    index_catalog("http://q", "catalog", emb, ENTRIES, client=client)
    for p in fake.collections["catalog"]["points"].values():
        assert set(p["payload"]) == {"type", "id", "label", "text"}


def test_any_failure_falls_back_to_keyword_search():
    keyword = KeywordCatalogSearch(ENTRIES)
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    s = QdrantCatalogSearch("http://q", "catalog", HashingEmbedder(), keyword, client=down)
    assert s.search("influenza samples")[0][0].label == "samples"
    boom = httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused"))))
    assert QdrantCatalogSearch("http://q", "catalog", HashingEmbedder(), keyword, client=boom).search("influenza samples")[0][0].label == "samples"

    class BrokenEmbedder:
        model = "x"

        def embed(self, texts):
            raise RuntimeError("gateway down")
    assert QdrantCatalogSearch("http://q", "catalog", BrokenEmbedder(), keyword, client=down).search("wastewater norovirus")[0][0].label == "wastewater"
