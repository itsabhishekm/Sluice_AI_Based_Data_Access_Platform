"""Retrieval quality of the visitor catalog search: MRR, Recall@k and Hit@k.

  python -m evals.harness.run_retrieval                 # keyword baseline, no services needed
  python -m evals.harness.run_retrieval --qdrant        # also the embedding search (needs SLUICE_QDRANT_URL and the LLM gateway env)
Dataset: evals/datasets/retrieval_golden.json
"""
import argparse
import json
import os
from pathlib import Path

from evals.harness import _paths  # noqa: F401  (sets sys.path)
from evals.harness.metrics import hit_rate_at_k, mrr, recall_at_k

DATA = Path(__file__).resolve().parents[1] / "datasets" / "retrieval_golden.json"
KS = (1, 3, 5)


def evaluate(search, queries: list[dict]) -> dict:
    ranked = []
    for q in queries:
        chunks, _ = search.search(q["q"], max(KS))
        ranked.append(([c.id for c in chunks], set(q["relevant"])))
    out = {"queries": len(queries), "MRR": round(mrr(ranked), 3)}
    for k in KS:
        out[f"Recall@{k}"] = round(sum(recall_at_k(r, rel, k) for r, rel in ranked) / len(ranked), 3)
        out[f"Hit@{k}"] = round(sum(hit_rate_at_k(r, rel, k) for r, rel in ranked) / len(ranked), 3)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--qdrant", action="store_true")
    ap.add_argument("--data", default=str(DATA))
    args = ap.parse_args()
    from sluice_agents import KeywordCatalogSearch  # noqa: PLC0415
    ds = json.loads(Path(args.data).read_text(encoding="utf-8"))
    print("keyword baseline:", json.dumps(evaluate(KeywordCatalogSearch(ds["entries"]), ds["queries"])))
    if args.qdrant:
        from sluice_agents.retrieval import QdrantCatalogSearch, index_catalog  # noqa: PLC0415
        from sluice_ai_gateway import embedder_from_env  # noqa: PLC0415
        url, coll = os.environ["SLUICE_QDRANT_URL"], "eval_catalog"
        emb = embedder_from_env(dict(os.environ))
        index_catalog(url, coll, emb, ds["entries"], api_key=os.environ.get("SLUICE_QDRANT_API_KEY"))
        vec = QdrantCatalogSearch(url, coll, emb, KeywordCatalogSearch([]), api_key=os.environ.get("SLUICE_QDRANT_API_KEY"))
        print("embedding search:", json.dumps(evaluate(vec, ds["queries"])))


if __name__ == "__main__":
    main()
