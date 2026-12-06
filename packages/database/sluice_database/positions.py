"""Place a closed session on the user's live knowledge map (drift design, sections 3.2, 4 and 6).

For each topic and cell the session entered: its zone (core, adjacent, outside). The session's zone is the worst of them.
The threat score is S x P x R, three small integers an admin can recompute by hand:
  S  highest tier among the cells touched: tier 0 -> 0, 1 -> 1, 2 -> 3, 3 -> 5
  P  1 aggregate, 2 grouped with some small groups, 3 row-level, 4 row-level narrowed below k rows
  R  1 at most one tier-2 column, 2 two tier-2 columns, 3 three or more (or one tier-2 column joined across datasets)
Bands: low (5 or less), elevated (6 to 17), high (18 or more). All values are the design's starting values.
Everything here comes from recorded facts, so a replay gives the same answer.
"""
from uuid import UUID

from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

from .settings import get_setting

S_BY_TIER = {0: 0, 1: 1, 2: 3, 3: 5}
WORST = {"core": 0, "adjacent": 1, "outside": 2}

log = get_logger("drift")


def band(t: int) -> str:
    return "low" if t <= 5 else "elevated" if t <= 17 else "high"


def score(cells: list[dict], activities: list[str], smallest_group: int | None, k: int) -> tuple[int, int, int]:
    """(S, P, R) from the cells touched and how the data was pulled."""
    s = max((S_BY_TIER.get(int(c.get("tier", 1)), 5) for c in cells), default=0)
    narrowed = smallest_group is not None and smallest_group < k
    if "row_level" in activities or "export" in activities:
        p = 4 if narrowed else 3
    elif "aggregate" in activities:
        p = 2 if narrowed else 1
    else:
        p = 1
    tier2 = [c for c in cells if int(c.get("tier", 1)) == 2]
    tables = {c.get("table") for c in cells}
    r = 3 if len(tier2) >= 3 or (tier2 and "join" in activities and len(tables) > 1) else 2 if len(tier2) == 2 else 1
    return s, p, r


def resolve_session(conn: Connection, session_id: UUID) -> dict | None:
    """Write the session's position and the topics and cells it entered. Returns None when there is nothing to judge against
    (no live map, no facts) or the session was already placed."""
    row = conn.execute(text(
        "SELECT sf.user_id, sf.cells_touched, sf.activity_types, sf.smallest_group FROM monitor.session_facts sf WHERE sf.session_id = :s"),
        {"s": session_id}).first()
    if row is None:
        return None
    uid, cells, activities, smallest = row
    m = conn.execute(text("SELECT map_id FROM monitor.user_maps WHERE user_id = :u AND status = 'live'"), {"u": uid}).scalar()
    if m is None:
        return None
    if conn.execute(text("SELECT 1 FROM monitor.session_positions WHERE session_id = :s"), {"s": session_id}).first():
        return None
    ids = {(t, c): cid for cid, t, c in conn.execute(text(
        "SELECT col.column_id, t.name, col.name FROM catalog.catalog_columns col JOIN catalog.catalog_tables t USING (table_id)"))}
    in_map = {r[0] for r in conn.execute(text("SELECT column_id FROM monitor.map_cells WHERE map_id = :m"), {"m": m})}
    entries: list[tuple[str, UUID, str]] = []
    for c in cells:
        cid = ids.get((c.get("table"), c.get("column")))
        if cid is not None:
            entries.append(("cell", cid, "core" if cid in in_map else "outside"))   # cells are never adjacent
    topic_zone = {t: z for t, z in conn.execute(text("SELECT topic_id, zone FROM monitor.map_topics WHERE map_id = :m"), {"m": m})}
    intent = conn.execute(text("SELECT topic_ids FROM monitor.session_intents WHERE session_id = :s"), {"s": session_id}).scalar() or []
    for t in intent:
        entries.append(("topic", t, topic_zone.get(t, "outside")))
    zone = max((z for _, _, z in entries), key=WORST.__getitem__, default="core")
    k = int(get_setting(conn, "k_small_cohort"))
    s, p, r = score(cells, list(activities), smallest, k)
    conn.execute(text("INSERT INTO monitor.session_positions (session_id, user_id, map_id, zone, s_value, p_value, r_value, threat_band) "
                      "VALUES (:s, :u, :m, :z, :S, :P, :R, :b)"), {"s": session_id, "u": uid, "m": m, "z": zone, "S": s, "P": p, "R": r, "b": band(s * p * r)})
    for kind, ref, z in entries:
        first = not conn.execute(text("SELECT 1 FROM monitor.session_entries WHERE user_id = :u AND kind = :k AND ref_id = :r"),
                                 {"u": uid, "k": kind, "r": ref}).first()
        conn.execute(text("INSERT INTO monitor.session_entries (session_id, user_id, map_id, kind, ref_id, zone, first_for_user) "
                          "VALUES (:s, :u, :m, :k, :r, :z, :f) ON CONFLICT DO NOTHING"), {"s": session_id, "u": uid, "m": m, "k": kind, "r": ref, "z": z, "f": first})
    log.decision("session placed on the user's map", session=str(session_id)[:8], zone=zone, S=s, P=p, R=r, T=s * p * r, band=band(s * p * r), entries=len(entries))
    return {"zone": zone, "S": s, "P": p, "R": r, "T": s * p * r, "band": band(s * p * r), "entries": len(entries)}
