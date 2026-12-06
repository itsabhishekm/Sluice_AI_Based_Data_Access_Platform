"""Plain-Python metrics for the Sluice evaluations. No model or database needed, so they are easy to test and to trust.

Retrieval:   reciprocal_rank / mrr, recall_at_k, hit_rate_at_k
Detection:   confusion, prf (precision, recall, F1)
Text-to-SQL: result_sets_match, execution_accuracy
"""
from collections import Counter
from collections.abc import Iterable


def reciprocal_rank(ranked: list[str], relevant: set[str]) -> float:
    """1 / rank of the first relevant result; 0 when none is returned."""
    for i, r in enumerate(ranked, 1):
        if r in relevant:
            return 1.0 / i
    return 0.0


def mrr(cases: Iterable[tuple[list[str], set[str]]]) -> float:
    cases = list(cases)
    return sum(reciprocal_rank(r, rel) for r, rel in cases) / len(cases) if cases else 0.0


def recall_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    """Share of the relevant items found in the top k."""
    return len(set(ranked[:k]) & relevant) / len(relevant) if relevant else 0.0


def hit_rate_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    return 1.0 if set(ranked[:k]) & relevant else 0.0


def confusion(pairs: Iterable[tuple[bool, bool]]) -> dict[str, int]:
    """pairs of (expected, predicted)."""
    c = Counter()
    for exp, pred in pairs:
        c[("tp" if pred else "fn") if exp else ("fp" if pred else "tn")] += 1
    return {k: c.get(k, 0) for k in ("tp", "fp", "fn", "tn")}


def prf(c: dict[str, int]) -> dict[str, float]:
    p = c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else 0.0
    r = c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else 0.0
    return {"precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0}


def _norm(rows: list[dict], ordered: bool) -> list:
    out = [tuple(sorted((k, round(v, 6) if isinstance(v, float) else v) for k, v in r.items())) for r in rows]
    return out if ordered else sorted(out, key=repr)


def result_sets_match(gold: list[dict], predicted: list[dict], ordered: bool = False) -> bool:
    """Execution match: same rows, ignoring row order (unless the question asks for an order) and tiny float noise."""
    return _norm(gold, ordered) == _norm(predicted, ordered)


def execution_accuracy(cases: Iterable[tuple[list[dict], list[dict] | None, bool]]) -> float:
    """cases of (gold_rows, predicted_rows or None when no SQL ran, ordered). A refused or failed question counts as wrong."""
    cases = list(cases)
    ok = sum(1 for g, p, o in cases if p is not None and result_sets_match(g, p, o))
    return ok / len(cases) if cases else 0.0
