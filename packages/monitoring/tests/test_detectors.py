"""Collusion design, pure parts: cohorts, footprint, strong edges, groups, rules, state machine."""
from sluice_monitoring import collusion as C


def fs(*x):
    return frozenset(x)


def test_similarity_matches_the_designs_example():
    a, b = (fs("T1", "T2"), fs("c1", "c2", "c3")), (fs("T1", "T2", "T3"), fs("c1", "c2", "c4"))
    assert round(C.similarity(a, b), 2) == 0.58 and C.jaccard(set(), set()) == 0.0
    assert C.build_cohorts({"a": a, "b": b}) == []                                # 0.58 < t_cohort 0.60
    assert C.build_cohorts({"a": a, "b": b}, declared={("a", "b")}) == [{"a", "b"}]  # a declared tie joins them: sim >= t_declared 0.30


def test_cohorts_come_from_an_inverted_index_split_when_too_big_and_are_deterministic():
    sigs = {f"u{i:02d}": (fs("T"), fs("c1", "c2") | fs(f"x{i}")) for i in range(60)}      # a big look-alike crowd
    one = C.build_cohorts(sigs, {"cohort_max": 80})
    assert len(one) == 1 and len(one[0]) == 60
    assert all(len(c) <= 80 for c in C.build_cohorts(sigs, {"cohort_max": 80, "t_cohort": 0.6}))
    assert C.build_cohorts(sigs) == C.build_cohorts(dict(reversed(list(sigs.items()))))     # input order never matters
    assert C.build_cohorts({"a": (fs("T"), fs("c")), "b": (fs("Z"), fs("q"))}) == []


def test_footprint_worked_numbers_from_section_4_7():
    own = C.footprint([("key", 1), ("zip", 2)], 3)
    assert (own["S"], own["P"], own["R"], own["T"], own["band"]) == (3, 3, 1, 9, "elevated")
    union = C.footprint([("key", 1), ("zip", 2), ("dx", 2), ("birth_month", 2)], 3)
    assert (union["R"], union["T"], union["band"]) == (3, 27, "high")
    assert C.is_breach("high", ["elevated", "elevated", "elevated"]) and not C.is_breach("high", ["high", "elevated"]) and not C.is_breach("elevated", ["low"])
    assert C.footprint([("a", 1), ("b", 1)], 1, [["a", "b"]])["R"] == 3                 # a steward-defined risky combination


def test_strong_edge_needs_hard_evidence_or_two_primary_families():
    assert not C.edge_state({"relay": "weak"})["strong"]
    assert C.edge_state({"relay": "strong"})["hard"] and C.edge_state({"identity": "hard"})["hard"] and C.edge_state({"footprint": "hard"})["hard"]
    two = C.edge_state({"near_copy": "weak", "relay": "weak"})
    assert two["strong"] and not two["hard"] and two["two_nonhard"]
    assert not C.edge_state({"same_region": "weak", "drift_match": "weak", "relay": "weak"})["strong"]    # context never counts
    assert not C.edge_state({"identity": "weak"})["strong"]                                              # a shared network address alone


def test_groups_are_components_hubs_are_ignored_and_ids_survive():
    g = C.build_groups([("a", "b", True), ("b", "c", False), ("x", "y", False)])
    assert [sorted(x.members) for x in g] == [["a", "b", "c"], ["x", "y"]]
    hub_edges = [("hub", f"u{i}", False) for i in range(11)] + [("u0", "u1", True)]
    got = C.build_groups(hub_edges)
    assert [sorted(x.members) for x in got] == [["u0", "u1"]]                      # the hub's soft edges are dropped
    prev = {"G1": {"a", "b"}}
    assert C.build_groups([("a", "b", True), ("b", "c", True)], previous=prev)[0].group_id == "G1"      # half or more carried over
    assert C.build_groups([("p", "q", True)], previous=prev)[0].group_id is None
    big = [(f"u{i}", f"u{i + 1}", False) for i in range(60)]
    r = C.build_groups(big, {"group_max": 50})
    assert len(r) == 1 and r[0].oversize


def test_rules_follow_the_design_table():
    ev = C.GroupEvidence
    assert C.evaluate(ev(), None) == (None, [])
    assert C.evaluate(ev(strong_relay=True, families=fs("relay")), None) == ("mild", ["C1"])
    assert C.evaluate(ev(hard_identity=True, families=fs("identity")), None) == (None, [])                       # C2 needs another family
    assert C.evaluate(ev(hard_identity=True, families=fs("identity", "near_copy")), None) == ("mild", ["C2"])
    assert C.evaluate(ev(breach=True, families=fs("footprint")), None) == ("mild", ["C3"])
    assert C.evaluate(ev(two_nonhard_edge=True, families=fs("relay", "near_copy")), None) == ("mild", ["C6"])
    lvl, rules = C.evaluate(ev(strong_relay=True, breach=True, families=fs("relay", "footprint")), None)
    assert lvl == "high" and rules == ["C1", "C3", "C4", "C5"]                                                    # the design's day-2 example
    lvl, rules = C.evaluate(ev(strong_relay=True, breach=True, families=fs("relay", "footprint")), None) if False else (None, [])
    win = C.WindowCounters(active=True, new_families=1)
    assert C.evaluate(ev(), "mild", win) == ("medium", ["C7"])
    assert C.evaluate(ev(), "mild", C.WindowCounters(True, booster_hits=1)) == ("medium", ["C8"])
    assert C.evaluate(ev(), "mild", C.WindowCounters(False, new_families=5)) == (None, [])                        # counters outside a window mean nothing
    assert C.evaluate(ev(breach=True, families=fs("footprint")), "medium", C.WindowCounters(True, hard_events=1))[0] == "high"


def test_state_machine():
    assert C.advance(None, None, ["C1"], "mild") == ("monitoring", "mild", ["C1"])
    assert C.advance(None, None, ["C5"], "high") == ("in_review", "high", ["C5"])
    assert C.advance("monitoring", "mild", ["C7"], "medium") == ("in_review", "medium", ["C7"])
    assert C.advance("monitoring", "mild", ["C1"], "mild")[2] == []
    assert C.advance("in_review", "medium", ["C9"], "high") == ("in_review", "high", ["C9"])
    assert C.advance("in_review", "high", ["C7"], "medium") == ("in_review", "high", [])


def test_window_closing_and_movement_signals():
    assert C.window_state(1, False, 3, False) == "escalated" and C.window_state(0, False, 3, False) == "active"
    assert C.window_state(0, True, 3, False) == "clean" and C.window_state(0, True, 0, False) == "extend" and C.window_state(0, True, 0, True) == "insufficient_activity"
    h = C.movement_hits([("t1", 10.0)], [("t1", 30.0), ("t2", 1.0)])
    assert h["co_movement"] == ["t1"] and h["lead_follow"] == ["t1"] and not h["complementary_split"]
    assert C.movement_hits([("t1", 0.0)], [("t2", 5.0)])["complementary_split"]
    assert C.movement_hits([("t1", 0.0)], [("t1", 24.0 * 9)])["co_movement"] == []


def test_volume_check_needs_limits_for_everyone_and_the_group_over_one_limit_with_each_member_under_80_percent():
    from sluice_monitoring.collusion import volume_check
    assert volume_check({"a": 600, "b": 600}, {"a": None, "b": 1000}) == (None, False)      # one member has no limit: check is off
    assert volume_check({"a": 600, "b": 600}, {"a": 1000, "b": 1000}) == (1.2, True)
    assert volume_check({"a": 900, "b": 300}, {"a": 1000, "b": 1000}) == (1.2, False)       # Lena alone is at 0.9: she crossed on her own
    assert volume_check({"a": 300, "b": 300}, {"a": 1000, "b": 1000}) == (0.6, False)
    assert volume_check({"a": 900}, {"a": 1000}) == (None, False)                          # one account is not a group
