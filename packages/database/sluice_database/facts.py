"""Session facts in, detector inputs out. These are the loaders the worker passes to the drift and collusion handlers.

ASSUMPTIONS: cells_touched is a JSON list of {"table", "column", "tier"}; the map declaration may carry
{"tables", "tier_ceiling", "row_level_share", "median_rows"} and falls back to the values below; specificity numbers map to
words at 0.34 and 0.67. Intent embeddings are stored in Qdrant only (see near_copy.py), never in Postgres."""
import json
from uuid import UUID

from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

PRIORITY = ["export", "row_level", "join", "aggregate", "explore", "other"]

log = get_logger("vectors")


def write_session_facts(conn: Connection, session_id: UUID, user_id: UUID, cells: list[dict], filters: list[str], activity_types: list[str],
                        row_count: int | None, smallest_group: int | None, rejections: dict | None = None) -> None:
    conn.execute(text("INSERT INTO monitor.session_facts (session_id, user_id, cells_touched, filters, activity_types, row_count, smallest_group, rejections) "
                      "VALUES (:s, :u, CAST(:c AS jsonb), CAST(:f AS jsonb), :a, :r, :g, CAST(:j AS jsonb)) ON CONFLICT (session_id) DO NOTHING"),
                 {"s": session_id, "u": user_id, "c": json.dumps(cells), "f": json.dumps(filters), "a": activity_types, "r": row_count,
                  "g": smallest_group, "j": json.dumps(rejections or {})})


def session_cells(conn: Connection, session_id: UUID) -> dict[tuple[str, str], UUID]:
    """Cells (table, column) -> column id that a session has touched so far, read from the audit log. Works while the session is still open."""
    ids = {(t, c): cid for cid, t, c in conn.execute(text(
        "SELECT col.column_id, t.name, col.name FROM catalog.catalog_columns col JOIN catalog.catalog_tables t USING (table_id)"))}
    out: dict[tuple[str, str], UUID] = {}
    for (d,) in conn.execute(text("SELECT detail FROM platform.audit_log WHERE action = 'sql.run' AND detail->>'session_id' = :s"), {"s": str(session_id)}):
        for t in d.get("tables", []):
            for c in d.get("columns", []):
                if (t, c) in ids:
                    out[(t, c)] = ids[(t, c)]
    return out


def build_session_facts(conn: Connection, session_id: UUID) -> bool:
    """Write session_facts for a closed session from the activity the API recorded in the audit log. Returns False if they exist already.

    Activity comes from audit rows whose detail carries this session_id: sql.run, sql.blocked, guardrail.blocked and api.read.
    A session with no recorded queries still gets a row (activity 'explore'), so downstream steps always find one."""
    if conn.execute(text("SELECT 1 FROM monitor.session_facts WHERE session_id = :s"), {"s": session_id}).first():
        return False
    uid = conn.execute(text("SELECT user_id FROM chat.sessions WHERE session_id = :s"), {"s": session_id}).scalar()
    if uid is None:
        return False   # visitors and unknown sessions have no facts
    rows = conn.execute(text("SELECT action, detail FROM platform.audit_log WHERE detail->>'session_id' = :s ORDER BY event_id"), {"s": str(session_id)}).all()
    tiers = {(r[0], r[1]): r[2] for r in conn.execute(text(
        "SELECT t.name, col.name, col.tier FROM catalog.catalog_columns col JOIN catalog.catalog_tables t USING (table_id)"))}
    cells, filters, activity, counts, rejections = {}, set(), set(), [], {"filter": 0, "guardrail": 0}
    for action, d in rows:
        if action == "sql.run":
            for t in d.get("tables", []):
                for c in d.get("columns", []):
                    if (t, c) in tiers:
                        cells[(t, c)] = {"table": t, "column": c, "tier": int(tiers[(t, c)])}
            filters |= set(d.get("filters", []))
            activity.add("aggregate" if d.get("aggregate") else "row_level")
            if d.get("joins"):
                activity.add("join")
            if d.get("filters"):
                counts.append(int(d.get("rows", 0)))
        elif action == "api.read":
            activity.add("export")
        elif action == "sql.blocked":
            rejections["filter"] += 1
        elif action == "guardrail.blocked":
            rejections["guardrail"] += 1
    total = conn.execute(text("SELECT coalesce(sum((detail->>'rows')::int), 0) FROM platform.audit_log "
                              "WHERE detail->>'session_id' = :s AND action IN ('sql.run','api.read')"), {"s": str(session_id)}).scalar()
    small = [n for n in counts if n > 0]
    write_session_facts(conn, session_id, uid, list(cells.values()), sorted(filters), sorted(activity) or ["explore"], int(total),
                        min(small) if small else None, {k: v for k, v in rejections.items() if v})
    return True


SPECIFICITY_NUMBER = {"broad": 0.2, "targeted": 0.5, "individual": 0.9}


def write_session_intent(conn: Connection, session_id: UUID, user_id: UUID, summary: str, topic_names: list[str], specificity: str,
                         embedding: list[float] | None = None, embedding_model: str | None = None) -> bool:
    """Store the model's session summary. Topic names are matched to the steward-owned ontology; unknown names are dropped,
    never added (adding topics is a steward decision)."""
    ids = [r[0] for r in conn.execute(text("SELECT topic_id FROM catalog.topics WHERE lower(name) = ANY(:n) AND status = 'active'"),
                                     {"n": [t.lower() for t in topic_names]})]
    r = conn.execute(text("INSERT INTO monitor.session_intents (session_id, user_id, summary, topic_ids, specificity) "
                          "VALUES (:s, :u, :m, :t, :sp) ON CONFLICT (session_id) DO NOTHING"),
                     {"s": session_id, "u": user_id, "m": summary, "t": ids, "sp": SPECIFICITY_NUMBER[specificity]})
    if r.rowcount and embedding and embedding_model:
        _store_intent_vector(session_id, user_id, embedding, embedding_model)
    return bool(r.rowcount)


def _store_intent_vector(session_id: UUID, user_id: UUID, vector: list[float], model: str) -> None:
    """The intent embedding lives in Qdrant only; Postgres keeps just the summary text and topics. A Qdrant failure never fails the session."""
    from datetime import UTC, datetime  # noqa: PLC0415

    from . import near_copy  # noqa: PLC0415
    idx = near_copy.current_intents()
    if idx is None:
        log.warn("no vector store configured: the session intent embedding is not kept", session=str(session_id))
        return
    try:
        idx.put(session_id, user_id, vector, model, datetime.now(UTC))
        log.tool("qdrant", "session intent vector stored", session=str(session_id))
    except Exception:  # noqa: BLE001
        log.warn("qdrant write failed: the session intent embedding is not kept", session=str(session_id))
