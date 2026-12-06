from sluice_monitoring import Position, advance, session_rules, top_level, view_rules, window_rules, window_state

P = dict(zone="core", band="low", necessity="necessary", activity_allowed=True, sensitive_outside=False, narrowed_rows=False)


def pos(**kw):
    return Position(**{**P, **kw})


def test_session_rules_follow_the_design_table():
    assert session_rules(pos()) == []                                                      # session 1 of the worked example
    assert session_rules(pos(zone="adjacent", band="elevated", necessity="not_necessary", activity_allowed=False)) == ["R2"]   # session 2
    assert session_rules(pos(band="elevated", necessity="not_necessary")) == ["R2"]
    assert session_rules(pos(band="elevated", necessity="necessary", activity_allowed=False)) == ["R2"]    # activity not allowed in the map
    assert session_rules(pos(band="high", necessity="partly")) == ["R2"]
    assert session_rules(pos(band="elevated", necessity="partly")) == []                   # partly only counts at the high band
    assert session_rules(pos(band="low", necessity="not_necessary")) == []                 # a low band never raises R2
    assert session_rules(pos(zone="outside")) == ["R3"]
    assert session_rules(pos(zone="outside", sensitive_outside=True)) == ["R1"]            # R1 takes the place of R3
    assert session_rules(pos(narrowed_rows=True)) == ["R1"]


def test_view_and_window_rules():
    assert view_rules(3, 0, True) == ["R4"] and view_rules(2, 0, True) == [] and view_rules(5, 0, False) == []
    assert view_rules(0, 1, False) == ["R7"] and view_rules(4, 1, True) == ["R7", "R4"]
    assert window_rules(True, True, False, 0) == ["R5"]
    assert window_rules(True, False, True, 0) == ["R6"] and window_rules(True, False, False, 2) == ["R6"] and window_rules(True, False, False, 1) == []
    assert window_rules(False, True, True, 5) == []


def test_state_machine_walks_the_worked_example():
    state = advance(None, None, ["R2"])
    assert state == ("monitoring", "mild", ["R2"])
    state = advance(state[0], state[1], ["R4"])
    assert state[:2] == ("in_review", "medium")                                            # session 3
    state = advance(state[0], state[1], ["R1"])
    assert state[:2] == ("in_review", "high") and "R8" in state[2]                         # session 4


def test_state_machine_edges():
    assert advance(None, None, ["R1"])[:2] == ("in_review", "high")
    assert advance(None, None, ["R7"])[:2] == ("in_review", "high")
    assert advance(None, None, ["R4"]) == (None, None, [])                                 # no window, no R4
    assert advance("monitoring", "mild", ["R1"])[:2] == ("in_review", "high")
    assert advance("in_review", "medium", ["R5"])[:2] == ("in_review", "high")             # a medium flag with another trigger
    assert "R8" in advance("in_review", "medium", ["R6"])[2]
    assert advance("in_review", "high", ["R1"])[:2] == ("in_review", "high")
    assert advance("monitoring", "mild", []) == ("monitoring", "mild", [])


def test_window_closing_rules():
    assert window_state(2, 5, False, 0, False) == "active"
    assert window_state(5, 5, False, 0, False) == "clean"
    assert window_state(3, 5, True, 0, False) == "clean"
    assert window_state(1, 5, True, 0, False) == "extend"                                  # too little activity: extend once
    assert window_state(1, 5, True, 0, True) == "insufficient_activity"
    assert window_state(1, 5, False, 1, False) == "escalated"


def test_r10_meaning_mismatch_is_a_mild_finding_that_yields_to_r1():
    assert session_rules(pos(intent_mismatch=True)) == ["R10"]
    assert top_level(["R10"]) == "mild"
    assert session_rules(pos(intent_mismatch=True, sensitive_outside=True, zone="outside")) == ["R1"]
    assert session_rules(pos()) == []
