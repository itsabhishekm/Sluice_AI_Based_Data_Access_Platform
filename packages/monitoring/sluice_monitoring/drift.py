"""Drift rules R1-R9 and the flag state machine, as in the drift design (sections 10 and 11).

Pure code: no database, no model. The rule engine is the only thing that opens, escalates or closes a flag, and it does so from
three inputs: where a session sat on the user's map (position), what the monitor counted in the open window, and what a view change did.
Levels: R1, R7 and R8 give high; R4, R5 and R6 give medium; R2, R3 and R10 give mild; R9 closes a flag as clean.
R10 is the meaning check: the session's intent (an embedding of what the person did) is far from the purpose they declared (an embedding of what they said
they would do). It is a mild finding, like R3, so it opens a monitoring window rather than a review, and inside a window it counts toward R5.
"""
from dataclasses import dataclass

DEFAULT_CONFIG = {
    "window_sessions": 5, "window_days": 14, "min_sessions_for_clean": 2,     # section 11.1 and 11.3
    "view_delta_trigger": 3,                                                   # R4: sensitivity_delta of 3 or more
    "rejection_trigger": 2,                                                    # R6: two or more PII or guardrail rejections
    "intent_similarity_floor": 0.30,                                           # R10: cosine between the session intent and the declared purpose
    "k_small_cohort": 10, "proposal_sessions": 3, "proposal_days": 30,        # section 11.4
}
LEVEL = {"R1": "high", "R2": "mild", "R3": "mild", "R4": "medium", "R5": "medium", "R6": "medium", "R7": "high", "R8": "high", "R10": "mild"}
RANK = {"mild": 0, "medium": 1, "high": 2}
BAND_RANK = {"low": 0, "elevated": 1, "high": 2}


@dataclass(frozen=True)
class Position:
    zone: str                      # core | adjacent | outside
    band: str                      # low | elevated | high
    necessity: str | None          # necessary | partly | not_necessary | None (the judge did not run)
    activity_allowed: bool         # every activity of the session is allowed on the cells it touched
    sensitive_outside: bool        # a touched cell is outside the map and its tier is 2 or 3
    narrowed_rows: bool            # the result was row-level and narrowed below k
    intent_mismatch: bool = False  # R10: the session intent is far from the declared purpose (needs both vectors; False when either is missing)


def session_rules(p: Position) -> list[str]:
    """R1, R2, R3 for one session. R3 yields to R1: an outside sensitive cell is R1, not a mild finding."""
    out: list[str] = []
    if p.sensitive_outside or p.narrowed_rows:
        out.append("R1")
    unneeded = BAND_RANK[p.band] >= 1 and (p.necessity == "not_necessary" or not p.activity_allowed)
    partly_needed_high = p.band == "high" and p.necessity == "partly"
    if p.zone in ("core", "adjacent") and (unneeded or partly_needed_high):
        out.append("R2")
    if p.zone == "outside" and not p.sensitive_outside:
        out.append("R3")
    if p.intent_mismatch and "R1" not in out:
        out.append("R10")
    return out


def view_rules(sensitivity_delta: int, sensitive_outside: int, window_active: bool, cfg: dict | None = None) -> list[str]:
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    out = []
    if sensitive_outside > 0:
        out.append("R7")
    if window_active and sensitivity_delta >= c["view_delta_trigger"]:
        out.append("R4")
    return out


def window_rules(window_active: bool, mild_finding: bool, retried_sensitive: bool, rejections: int, cfg: dict | None = None) -> list[str]:
    """R5 and R6 only exist inside a window."""
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    if not window_active:
        return []
    out = []
    if mild_finding:
        out.append("R5")
    if retried_sensitive or rejections >= c["rejection_trigger"]:
        out.append("R6")
    return out


def top_level(rules: list[str]) -> str | None:
    levels = [LEVEL[r] for r in rules if r in LEVEL]
    return max(levels, key=RANK.__getitem__) if levels else None


def advance(status: str | None, level: str | None, fired: list[str]) -> tuple[str | None, str | None, list[str]]:
    """The state machine of section 10.4. `status` None means no open flag. Returns (status, level, rules to record).
    R8 is added here: R1 or R7 while a flag is open, or a medium flag that gets another R4, R5 or R6."""
    rules = list(fired)
    if not rules:
        return status, level, rules
    new_level = top_level(rules)
    if status is None:
        if new_level is None or new_level == "medium":
            return None, None, []                       # R4, R5 and R6 mean nothing without a window
        return ("monitoring", "mild", rules) if new_level == "mild" else ("in_review", "high", rules)
    assert level is not None
    if status == "monitoring":
        if new_level == "high":
            return "in_review", "high", rules + (["R8"] if any(r in ("R1", "R7") for r in rules) else [])
        if new_level == "medium":
            return "in_review", "medium", rules
        return "monitoring", "mild", rules              # more mild findings are counted as R5 by the caller
    # in_review
    if new_level == "high" and level != "high":
        return "in_review", "high", rules + (["R8"] if any(r in ("R1", "R7") for r in rules) else [])
    if level == "medium" and new_level == "medium":
        return "in_review", "high", rules + ["R8"]
    return "in_review", level, rules


def window_state(sessions_seen: int, sessions_target: int, timed_out: bool, triggers: int, extended: bool, cfg: dict | None = None) -> str:
    """Section 11.3: 'active', 'clean', 'insufficient_activity' or 'extend'. `triggers` is the sum of the trigger counters."""
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    if triggers > 0:
        return "escalated"
    if sessions_seen >= sessions_target:
        return "clean"
    if timed_out:
        if sessions_seen < c["min_sessions_for_clean"]:
            return "insufficient_activity" if extended else "extend"
        return "clean"
    return "active"
