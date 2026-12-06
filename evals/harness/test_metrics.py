from evals.harness.metrics import (
    confusion,
    execution_accuracy,
    hit_rate_at_k,
    mrr,
    prf,
    recall_at_k,
    reciprocal_rank,
    result_sets_match,
)


def test_retrieval_metrics():
    assert reciprocal_rank(["a", "b", "c"], {"b"}) == 0.5 and reciprocal_rank(["a"], {"z"}) == 0.0
    assert mrr([(["a", "b"], {"a"}), (["a", "b"], {"b"})]) == 0.75
    assert recall_at_k(["a", "b", "c"], {"a", "c", "z"}, 3) == 2 / 3 and recall_at_k(["a", "b", "c"], {"a", "c"}, 1) == 0.5
    assert hit_rate_at_k(["x", "a"], {"a"}, 1) == 0.0 and hit_rate_at_k(["x", "a"], {"a"}, 2) == 1.0


def test_prf():
    c = confusion([(True, True), (True, False), (False, True), (False, False), (True, True)])
    assert c == {"tp": 2, "fp": 1, "fn": 1, "tn": 1}
    m = prf(c)
    assert round(m["precision"], 3) == 0.667 and round(m["recall"], 3) == 0.667 and round(m["f1"], 3) == 0.667
    assert prf({"tp": 0, "fp": 0, "fn": 0, "tn": 3})["f1"] == 0.0


def test_execution_accuracy():
    g = [{"a": 1, "b": 2.0}, {"a": 3, "b": 4.0}]
    assert result_sets_match(g, list(reversed(g))) and not result_sets_match(g, list(reversed(g)), ordered=True)
    assert execution_accuracy([(g, g, False), (g, None, False), (g, [{"a": 1, "b": 2.0}], False)]) == 1 / 3
