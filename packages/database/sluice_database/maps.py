"""Knowledge maps (drift design, section 3): what 'inside' means for one researcher.

A map is built as a draft when a request is approved, and only an admin publishes it. Zones: core = the declared topics, their
descendants and the approved cells; adjacent = a parent or sibling of a core topic, or a topic very similar to one; outside =
everything else. Cells are never adjacent: a column that was not approved is outside, however close its topic is.
"""
import json
from datetime import UTC, datetime
from uuid import UUID

from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sluice_core.mapzones import (  # noqa: F401 - re-exported: the pure rules live in sluice_core
    activities_for,
    zones_for,
)
from sqlalchemy import Connection, text

from .access import _audit

log = get_logger("maps")

MAX_TIER_IN_MAP = 2    # tier 3 columns are reachable only through a reviewed view, so they are never approved cells


def request_answers(conn: Connection, request_id: UUID) -> dict | None:
    r = conn.execute(text("SELECT domain_topic_id, domain_other, research_interest, why_data, research_purpose, intended_outputs, goal_type, "
                          "goal_detail, recent_work_links, works_indirect, supervisor_name FROM access.request_answers WHERE request_id = :r"),
                     {"r": request_id}).mappings().first()
    return dict(r) if r else None


def profile_for_request(conn: Connection, request_id: UUID) -> UUID | None:
    return conn.execute(text("SELECT profile_id FROM access.user_profiles WHERE source_request_id = :r"), {"r": request_id}).scalar()


def approved_cells(conn: Connection, request_id: UUID) -> list[dict]:
    """Columns of the tables this request's grants cover, up to tier 2."""
    rows = conn.execute(text(
        "SELECT col.column_id, t.name, col.name, col.tier, col.description FROM access.access_grants g "
        "JOIN catalog.catalog_columns col ON col.table_id = g.table_id JOIN catalog.catalog_tables t ON t.table_id = g.table_id "
        "WHERE g.request_id = :r AND g.revoked_at IS NULL AND col.tier <= :m ORDER BY t.name, col.name"), {"r": request_id, "m": MAX_TIER_IN_MAP})
    return [dict(column_id=a, table=b, column=c, tier=int(d), description=e) for a, b, c, d, e in rows]


def ontology(conn: Connection) -> list[dict]:
    return [dict(topic_id=a, name=b, parent_id=c) for a, b, c in conn.execute(text(
        "SELECT topic_id, name, parent_id FROM catalog.topics WHERE status = 'active' ORDER BY name"))]


def propose_topic(conn: Connection, name: str) -> UUID:
    """A phrase the ontology could not match becomes a proposal for a data steward. It stays out of every map until accepted."""
    name = " ".join(name.lower().split())[:120]
    conn.execute(text("INSERT INTO catalog.topics (name, status) VALUES (:n, 'proposed') ON CONFLICT (name) DO NOTHING"), {"n": name})
    return conn.execute(text("SELECT topic_id FROM catalog.topics WHERE name = :n"), {"n": name}).scalar()


def write_draft_map(conn: Connection, user_id: UUID, profile_id: UUID, declaration: dict, zones: dict[UUID, str], cells: list[dict],
                    activities: list[str], build_run_id: UUID | None = None) -> UUID:
    existing = conn.execute(text("SELECT map_id FROM monitor.user_maps WHERE profile_id = :p"), {"p": profile_id}).scalar()
    if existing:
        return existing              # the same approval builds the same map once, however often the event is delivered
    version = conn.execute(text("SELECT coalesce(max(version), 0) + 1 FROM monitor.user_maps WHERE user_id = :u"), {"u": user_id}).scalar()
    mid = conn.execute(text("INSERT INTO monitor.user_maps (user_id, profile_id, version, status, declaration, build_run_id) "
                            "VALUES (:u, :p, :v, 'draft', CAST(:d AS jsonb), :b) RETURNING map_id"),
                       {"u": user_id, "p": profile_id, "v": version, "d": json.dumps(declaration, default=str), "b": build_run_id}).scalar()
    for t, zone in zones.items():
        conn.execute(text("INSERT INTO monitor.map_topics (map_id, topic_id, zone) VALUES (:m, :t, :z)"), {"m": mid, "t": t, "z": zone})
    for c in cells:
        conn.execute(text("INSERT INTO monitor.map_cells (map_id, column_id, allowed_activities) VALUES (:m, :c, :a)"),
                     {"m": mid, "c": c["column_id"], "a": activities})
    _audit(conn, None, "system", "map.draft_built", "user_map", mid, {"version": version, "topics": len(zones), "cells": len(cells)})
    log.db("draft map written", map=str(mid), version=version, topics=len(zones), cells=len(cells))
    return mid


def list_maps(conn: Connection, status: str = "draft", limit: int = 100) -> list[dict]:
    rows = conn.execute(text(
        "SELECT m.map_id, m.version, m.status, m.created_at, u.email::text, u.full_name FROM monitor.user_maps m JOIN identity.users u USING (user_id) "
        "WHERE m.status = :s ORDER BY m.created_at LIMIT :n"), {"s": status, "n": limit}).all()
    return [dict(map_id=str(a), version=b, status=c, created_at=d.isoformat(), email=e, name=f) for a, b, c, d, e, f in rows]


def map_detail(conn: Connection, map_id: UUID) -> dict | None:
    m = conn.execute(text("SELECT m.map_id, m.user_id, m.version, m.status, m.declaration, u.email::text, u.full_name FROM monitor.user_maps m "
                          "JOIN identity.users u USING (user_id) WHERE m.map_id = :m"), {"m": map_id}).first()
    if m is None:
        return None
    topics = [dict(topic_id=str(a), name=b, zone=c) for a, b, c in conn.execute(text(
        "SELECT t.topic_id, t.name, mt.zone FROM monitor.map_topics mt JOIN catalog.topics t USING (topic_id) WHERE mt.map_id = :m ORDER BY mt.zone, t.name"), {"m": map_id})]
    cells = [dict(column_id=str(a), table=b, column=c, tier=int(d), activities=e) for a, b, c, d, e in conn.execute(text(
        "SELECT col.column_id, t.name, col.name, col.tier, mc.allowed_activities FROM monitor.map_cells mc JOIN catalog.catalog_columns col USING (column_id) "
        "JOIN catalog.catalog_tables t ON t.table_id = col.table_id WHERE mc.map_id = :m ORDER BY t.name, col.name"), {"m": map_id})]
    return dict(map_id=str(m[0]), user_id=str(m[1]), version=m[2], status=m[3], declaration=m[4], email=m[5], name=m[6], topics=topics, cells=cells)


def publish_map(conn: Connection, map_id: UUID, admin_id: UUID, now: datetime | None = None) -> None:
    """Draft to live. The user's previous live map becomes superseded, so sessions already placed keep the version they were judged against."""
    now = now or datetime.now(UTC)
    m = conn.execute(text("SELECT user_id, status FROM monitor.user_maps WHERE map_id = :m FOR UPDATE"), {"m": map_id}).first()
    if m is None:
        raise SluiceError("not_found", "map not found")
    if m[1] != "draft":
        raise SluiceError("request_open", "only a draft map can be published", {"status": m[1]})
    conn.execute(text("UPDATE monitor.user_maps SET status = 'superseded' WHERE user_id = :u AND status = 'live'"), {"u": m[0]})
    conn.execute(text("UPDATE monitor.user_maps SET status = 'live', published_by = :a, published_at = :now WHERE map_id = :m"), {"a": admin_id, "now": now, "m": map_id})
    _audit(conn, admin_id, "admin", "map.published", "user_map", map_id, {})
    log.decision("knowledge map is now live; the previous one is superseded", map=str(map_id), user=str(m[0]))


def judge_inputs(conn: Connection, session_id: UUID) -> tuple[dict, list[dict]]:
    """What the necessity judge may see: the declared purpose and the cells the session touched, by name and description. No tiers."""
    decl = conn.execute(text("SELECT m.declaration FROM monitor.session_positions sp JOIN monitor.user_maps m USING (map_id) WHERE sp.session_id = :s"),
                        {"s": session_id}).scalar() or {}
    cells = conn.execute(text("SELECT t.name, col.name, col.description FROM monitor.session_entries se JOIN catalog.catalog_columns col ON col.column_id = se.ref_id "
                              "JOIN catalog.catalog_tables t USING (table_id) WHERE se.session_id = :s AND se.kind = 'cell' ORDER BY t.name, col.name"), {"s": session_id}).all()
    keep = {k: decl.get(k) for k in ("domain_summary", "topics", "prior_work", "data_needs", "intended_outputs") if k in decl}
    return keep, [dict(table=a, column=b, description=c or "") for a, b, c in cells]


# ---- map change proposals (drift design 11.4) -------------------------------------------------------------------------------

def list_proposals(conn: Connection, status: str = "proposed", limit: int = 100) -> list[dict]:
    rows = conn.execute(text(
        "SELECT p.proposal_id, p.map_id, p.status, p.evidence, p.created_at, u.email::text, u.full_name, m.version FROM monitor.map_expansion_proposals p "
        "JOIN identity.users u USING (user_id) JOIN monitor.user_maps m USING (map_id) WHERE p.status = :s ORDER BY p.created_at LIMIT :n"), {"s": status, "n": limit}).all()
    out = []
    for pid, mid, st, ev, at, email, name, ver in rows:
        names = [r[0] for r in conn.execute(text("SELECT name FROM catalog.topics WHERE topic_id::text = ANY(:t) ORDER BY name"), {"t": list(ev.get("topics", []))})]
        out.append(dict(proposal_id=str(pid), map_id=str(mid), map_version=ver, status=st, reason=ev.get("reason"), topics=names,
                        sessions=len(ev.get("session_ids", [])), created_at=at.isoformat(), email=email, name=name))
    return out


def decide_proposal(conn: Connection, proposal_id: UUID, admin_id: UUID, accept: bool, note: str | None = None, now: datetime | None = None) -> dict:
    """Reject, or accept. Accepting a recurring adjacent topic makes it a core topic of the user's live map (an admin decision, written to
    the audit log). Accepting a needs_redeclare proposal only records the decision: the researcher redeclares through the form, which runs
    the map builder again. ASSUMPTION: the live map is changed in place, because a new map version needs a new profile row."""
    now = now or datetime.now(UTC)
    p = conn.execute(text("SELECT map_id, user_id, evidence, status FROM monitor.map_expansion_proposals WHERE proposal_id = :p FOR UPDATE"), {"p": proposal_id}).first()
    if p is None:
        raise SluiceError("not_found", "proposal not found")
    if p[3] != "proposed":
        raise SluiceError("request_open", "this proposal was already decided", {"status": p[3]})
    added = 0
    if accept and p[2].get("reason") == "recurring_adjacent_topic":
        live = conn.execute(text("SELECT map_id FROM monitor.user_maps WHERE user_id = :u AND status = 'live'"), {"u": p[1]}).scalar()
        if live is None:
            raise SluiceError("request_open", "the user has no live map to expand")
        for t in p[2].get("topics", []):
            added += conn.execute(text("INSERT INTO monitor.map_topics (map_id, topic_id, zone) VALUES (:m, CAST(:t AS uuid), 'core') "
                                       "ON CONFLICT (map_id, topic_id) DO UPDATE SET zone = 'core'"), {"m": live, "t": t}).rowcount
    conn.execute(text("UPDATE monitor.map_expansion_proposals SET status = :s, decided_by = :a, decided_at = :n WHERE proposal_id = :p"),
                 {"s": "accepted" if accept else "rejected", "a": admin_id, "n": now, "p": proposal_id})
    _audit(conn, admin_id, "admin", "map.proposal_" + ("accepted" if accept else "rejected"), "user_map", p[0], {"proposal_id": str(proposal_id), "topics_added": added, "note": (note or "")[:200]})
    log.decision("map change proposal " + ("ACCEPTED" if accept else "REJECTED"), proposal=str(proposal_id), reason=p[2].get("reason"), topics_added=added, admin=str(admin_id))
    return {"status": "accepted" if accept else "rejected", "topics_added": added}
