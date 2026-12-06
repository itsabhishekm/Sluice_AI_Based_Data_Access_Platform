"""Collusion detection as in the collusion design: signatures and cohorts, evidence families, strong edges, groups, the footprint
check, rules C1-C10 and the flag state machine. Pure code over plain values, so every number can be recomputed by hand.

Context evidence (same region, drift match, movement, declared tie) never creates a link or opens a flag. Cohorts only choose
which accounts to compare and mark which similarity is expected.
"""
from collections import defaultdict
from dataclasses import dataclass, field

DEFAULT_CONFIG = {
    "t_cohort": 0.60, "t_declared": 0.30, "cohort_max": 50, "w_topics": 0.5, "w_cells": 0.5,
    "r_max": 3, "id_max": 3, "near_copy": 0.90, "relay_hours": 72, "rarity_days": 90, "identity_days": 30,
    "edge_ttl_days": 30, "hub_degree": 10, "group_max": 50, "window_days": 14, "footprint_days": 7,
    "candidate_cap": 200, "m_days": 7, "lead_hours": 72, "risky_combinations": [], "enabled": True,
}
PRIMARY = ("relay", "footprint", "identity", "near_copy")
S_BY_TIER = {0: 0, 1: 1, 2: 3, 3: 5}
BAND_RANK = {"low": 0, "elevated": 1, "high": 2}
LEVEL_RANK = {"mild": 0, "medium": 1, "high": 2}


# ---- signatures and cohorts (section 3) -----------------------------------------------------------------------------------

def jaccard(a: frozenset | set, b: frozenset | set) -> float:
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def similarity(a: tuple[frozenset, frozenset], b: tuple[frozenset, frozenset], cfg: dict | None = None) -> float:
    """sim = w_topics x J(topics) + w_cells x J(cells). The design's example gives 0.5 x 0.67 + 0.5 x 0.50 = 0.58."""
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    return c["w_topics"] * jaccard(a[0], b[0]) + c["w_cells"] * jaccard(a[1], b[1])


def _components(nodes: list[str], edges: list[tuple[str, str]]) -> list[set[str]]:
    parent = {n: n for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    groups: dict[str, set[str]] = defaultdict(set)
    for n in nodes:
        groups[find(n)].add(n)
    return [g for _, g in sorted(groups.items())]


def build_cohorts(sigs: dict[str, tuple[frozenset, frozenset]], cfg: dict | None = None, declared: set[tuple[str, str]] | None = None) -> list[set[str]]:
    """Connected components of pairs with sim >= t_cohort, found through an inverted index (never all pairs). A declared tie joins two
    users only if sim >= t_declared. Cohorts over cohort_max users are split by raising the threshold in steps of 0.05."""
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    users = sorted(sigs)
    index: dict[tuple[str, str], list[str]] = defaultdict(list)
    for u in users:
        for t in sigs[u][0]:
            index[("t", str(t))].append(u)
        for x in sigs[u][1]:
            index[("c", str(x))].append(u)
    cand: set[tuple[str, str]] = set()
    for members in index.values():
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                cand.add((a, b))
    sims = {p: similarity(sigs[p[0]], sigs[p[1]], c) for p in sorted(cand)}
    for a, b in sorted(declared or set()):
        if a in sigs and b in sigs and (a, b) not in sims:
            sims[(a, b)] = similarity(sigs[a], sigs[b], c)

    def split(nodes: set[str], t: float) -> list[set[str]]:
        edges = [p for p, s in sims.items() if p[0] in nodes and p[1] in nodes and (s >= t or ((p in (declared or set())) and s >= c["t_declared"] and t == c["t_cohort"]))]
        parts = _components(sorted(nodes), edges)
        out: list[set[str]] = []
        for part in parts:
            if len(part) > c["cohort_max"] and t < 1.0:
                out += split(part, round(t + 0.05, 2))
            else:
                out.append(part)
        return out
    return [p for p in split(set(users), c["t_cohort"]) if len(p) > 1]


# ---- footprint (section 4.2) -----------------------------------------------------------------------------------------------

def threat_band(t: int) -> str:
    return "low" if t <= 5 else "elevated" if t <= 17 else "high"


def footprint(cells: list[tuple[str, int]], p: int, risky: list[list[str]] | None = None) -> dict:
    """cells = (column name, tier). S = highest tier value, R counts distinct tier 2 cells (3 for a steward-defined risky combination),
    P is the highest specificity reached on those cells."""
    names = {n for n, _ in cells}
    s = max((S_BY_TIER.get(t, 5) for _, t in cells), default=0)
    tier2 = {n for n, t in cells if t == 2}
    r = 3 if any(set(combo) <= names for combo in (risky or [])) else min(3, max(1, len(tier2)))
    t = s * p * r
    return {"S": s, "P": p, "R": r, "T": t, "band": threat_band(t)}


def is_breach(group_band: str, member_bands: list[str]) -> bool:
    """The group reaches the high band while every member's own band is elevated or lower."""
    return group_band == "high" and all(b != "high" for b in member_bands)


def volume_check(rows: dict[str, int], limits: dict[str, int | None]) -> tuple[float | None, bool]:
    """The volume check (design 4.2). `rows` is what each member pulled from the dataset in the window, `limits` each member's pull
    limit from their approval. It is on only when every member who pulled has a limit; otherwise it returns (None, False).
    V_G = the group's total rows / the largest single member limit. A breach needs V_G >= 1.0 while every member is under 0.8 of
    their own limit."""
    if len(rows) < 2 or any(not limits.get(u) for u in rows):
        return None, False
    v_group = sum(rows.values()) / max(int(limits[u]) for u in rows)  # type: ignore[arg-type]
    each_low = all(rows[u] / int(limits[u]) < 0.8 for u in rows)  # type: ignore[arg-type]
    return round(v_group, 4), v_group >= 1.0 and each_low


# ---- strong edges and groups (sections 4.5 and 10.1) ------------------------------------------------------------------------

def edge_state(families: dict[str, str]) -> dict:
    """families maps a family to its strength (weak, strong or hard). Hard evidence is strong relay, a shared client key or device
    (identity 'hard') or a footprint breach. A strong edge needs hard evidence or two primary families."""
    primary = {f for f in families if f in PRIMARY}
    hard = (families.get("relay") == "strong" or families.get("identity") == "hard" or "footprint" in families)
    two_nonhard = len(primary) >= 2 and not hard
    return {"strong": hard or len(primary) >= 2, "hard": hard, "two_nonhard": two_nonhard, "families": sorted(primary)}


@dataclass
class GroupResult:
    members: set[str]
    group_id: str | None = None
    oversize: bool = False
    hubs: set[str] = field(default_factory=set)


def build_groups(edges: list[tuple[str, str, bool]], cfg: dict | None = None, previous: dict[str, set[str]] | None = None) -> list[GroupResult]:
    """edges = (user_a, user_b, hard) for strong edges still inside edge_ttl. A user with more than hub_degree strong edges is a hub and
    its non-hard edges are ignored. Components are groups. A group of more than group_max drops non-hard edges and splits again; if it is
    still too big it is kept, marked oversize. A group keeps its id when at least half of its members carry over."""
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    degree: dict[str, int] = defaultdict(int)
    for a, b, _ in edges:
        degree[a] += 1
        degree[b] += 1
    hubs = {u for u, d in degree.items() if d > c["hub_degree"]}
    kept = [(a, b, h) for a, b, h in edges if h or (a not in hubs and b not in hubs)]

    def comps(es):
        nodes = sorted({u for a, b, _ in es for u in (a, b)})
        return _components(nodes, [(a, b) for a, b, _ in es]) if nodes else []
    results: list[GroupResult] = []
    for comp in comps(kept):
        if len(comp) <= c["group_max"]:
            results.append(GroupResult(comp, hubs=comp & hubs))
            continue
        hard_only = [(a, b, h) for a, b, h in kept if h and a in comp and b in comp]
        parts = comps(hard_only)
        if parts and max(len(p) for p in parts) <= c["group_max"]:
            results += [GroupResult(p, hubs=p & hubs) for p in parts]
        else:
            results.append(GroupResult(comp, oversize=True, hubs=comp & hubs))
    for r in sorted(results, key=lambda g: sorted(g.members)):
        best, overlap = None, 0
        for gid, old in sorted((previous or {}).items()):
            o = len(old & r.members)
            if o * 2 >= len(old) and o > overlap and gid not in {x.group_id for x in results}:
                best, overlap = gid, o
        r.group_id = best
    return sorted(results, key=lambda g: sorted(g.members))


# ---- rules C1-C10 and the state machine (sections 10 and 11) ---------------------------------------------------------------

@dataclass(frozen=True)
class GroupEvidence:
    strong_relay: bool = False
    hard_identity: bool = False                      # a shared client key or device
    families: frozenset = frozenset()                # every family that fired inside the group
    two_nonhard_edge: bool = False                   # a strong edge made of two non-hard primary families
    breach: bool = False


@dataclass(frozen=True)
class WindowCounters:
    active: bool = False
    new_families: int = 0
    new_relay_sessions: int = 0
    booster_hits: int = 0
    hard_events: int = 0


def opening_rules(ev: GroupEvidence) -> list[str]:
    out = []
    if ev.strong_relay:
        out.append("C1")
    if ev.hard_identity and (ev.families - {"identity"}):
        out.append("C2")
    if ev.breach:
        out.append("C3")
    if ev.two_nonhard_edge:
        out.append("C6")
    return out


def evaluate(ev: GroupEvidence, level: str | None, win: WindowCounters | None = None) -> tuple[str | None, list[str]]:
    """Rules in the order of section 10.5. `level` is the group's current flag level (None if no open flag)."""
    fired = opening_rules(ev)
    out_level = "mild" if fired else None
    if len(fired) >= 2:
        fired.append("C4")
        out_level = "medium"
    if ev.breach and (ev.strong_relay or ev.hard_identity):
        fired.append("C5")
        out_level = "high"
    if win and win.active:
        if win.new_families or win.new_relay_sessions:
            fired.append("C7")
            out_level = out_level if out_level in ("medium", "high") else "medium"
        if win.booster_hits:
            fired.append("C8")
            out_level = out_level if out_level in ("medium", "high") else "medium"
        if level == "medium" and (win.hard_events or ev.breach):
            fired.append("C9")
            out_level = "high"
    return out_level, fired


def advance(status: str | None, level: str | None, fired: list[str], new_level: str | None) -> tuple[str | None, str | None, list[str]]:
    """Section 10.6. Returns (status, level, rules). A medium or high flag only closes by an admin verdict."""
    if not fired or new_level is None:
        return status, level, []
    if status is None:
        return ("monitoring", "mild", fired) if new_level == "mild" else ("in_review", new_level, fired)
    if status == "monitoring":
        if new_level == "mild":
            return "monitoring", "mild", []              # nothing new
        return "in_review", new_level, fired
    assert level is not None
    if LEVEL_RANK[new_level] > LEVEL_RANK[level]:
        return "in_review", new_level, fired
    return "in_review", level, []


def window_state(counters_total: int, ended: bool, member_sessions: int, extended: bool) -> str:
    """Section 11.3: escalated, active, clean, extend or insufficient_activity."""
    if counters_total > 0:
        return "escalated"
    if not ended:
        return "active"
    if member_sessions == 0:
        return "insufficient_activity" if extended else "extend"
    return "clean"


# ---- movement signals (section 4.8, context only) ---------------------------------------------------------------------------

def movement_hits(entries_a: list[tuple[str, float]], entries_b: list[tuple[str, float]], cfg: dict | None = None) -> dict:
    """entries are (ref, hours) for a topic or cell newly entered outside the user's map. Both users must already be close on their maps.
    co_movement: the same new item within m_days. lead_follow: B enters it within lead_hours after A and not before.
    complementary_split: each enters something the other did not."""
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    a, b = dict(entries_a), dict(entries_b)
    shared = sorted(set(a) & set(b))
    co = [r for r in shared if abs(a[r] - b[r]) <= c["m_days"] * 24]
    lead = [r for r in shared if 0 < b[r] - a[r] <= c["lead_hours"] or 0 < a[r] - b[r] <= c["lead_hours"]]
    split = bool(set(a) - set(b)) and bool(set(b) - set(a)) and not shared
    return {"co_movement": co, "lead_follow": lead, "complementary_split": split}
