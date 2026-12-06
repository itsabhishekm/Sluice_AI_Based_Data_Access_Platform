"""Catalog reads. Everything here reads catalog.* only, so no data value can come out of it."""
from uuid import UUID

from sqlalchemy import Connection, text


def visitor_entries(conn: Connection) -> list[dict]:
    """What the visitor assistant may search: tables (with their column names), databases, and one overview of everything.
    Names and descriptions only, from catalog.*: no data value can be in here."""
    cols: dict = {}
    for tid, name in conn.execute(text("SELECT table_id, name FROM catalog.catalog_columns ORDER BY name")):
        cols.setdefault(tid, []).append(name)
    dbs: dict = {}
    for did, name, desc in conn.execute(text("SELECT database_id, name, description FROM catalog.catalog_databases ORDER BY name")):
        dbs[did] = dict(name=name, desc=desc or "", tables=[])
    out: list[dict] = []
    for tid, did, name, desc in conn.execute(text(
            "SELECT table_id, database_id, name, description FROM catalog.catalog_tables WHERE active AND visitor_visible ORDER BY name")):
        db = dbs.get(did, dict(name="", desc="", tables=[]))
        db["tables"].append(name)
        out.append({"type": "table", "id": str(tid), "label": name,
                    "text": f"Table {name} in the {db['name']} database. {desc or ''} Columns: {', '.join(cols.get(tid, []))}."})
    for did, d in dbs.items():
        if d["tables"]:
            out.append({"type": "database", "id": str(did), "label": d["name"], "text": f"Database {d['name']}: {d['desc']} Tables: {', '.join(d['tables'])}."})
    summary = "; ".join(f"{d['name']} ({', '.join(d['tables'])})" for d in dbs.values() if d["tables"])
    if summary:
        out.append({"type": "catalog", "id": "overview", "label": "Catalog overview", "text": f"All databases and tables on this platform: {summary}."})
    return out


def allowed_columns(conn: Connection, table_ids: list[UUID], max_tier: int = 2) -> dict[str, set[str]]:
    """table name -> column names at or below max_tier. Tier 3 is only reachable through a reviewed view."""
    out: dict[str, set[str]] = {}
    for tname, cname in conn.execute(text(
            "SELECT t.name, col.name FROM catalog.catalog_tables t LEFT JOIN catalog.catalog_columns col "
            "ON col.table_id = t.table_id AND col.tier <= :m WHERE t.table_id = ANY(:t)"), {"m": max_tier, "t": list(table_ids)}):
        out.setdefault(tname, set())
        if cname:
            out[tname].add(cname)
    return out


def column_meta(conn: Connection, table_ids: list[UUID]) -> list[dict]:
    return [dict(r._mapping) for r in conn.execute(text(
        "SELECT col.column_id, col.table_id, t.name AS table_name, col.name, col.tier FROM catalog.catalog_columns col "
        "JOIN catalog.catalog_tables t USING (table_id) WHERE col.table_id = ANY(:t)"), {"t": list(table_ids)})]


def granted_catalog(conn: Connection, table_ids: list[UUID]) -> list[dict]:
    """Tables with their columns and tiers, for the view builder screen. Metadata only."""
    tables: dict = {}
    for r in conn.execute(text("SELECT t.table_id, t.name, t.description, col.column_id, col.name AS col_name, col.tier, col.description AS col_desc "
                               "FROM catalog.catalog_tables t LEFT JOIN catalog.catalog_columns col USING (table_id) "
                               "WHERE t.table_id = ANY(:t) ORDER BY t.name, col.name"), {"t": list(table_ids)}):
        t = tables.setdefault(r.table_id, {"table_id": str(r.table_id), "name": r.name, "description": r.description, "columns": []})
        if r.column_id:
            t["columns"].append({"column_id": str(r.column_id), "name": r.col_name, "tier": r.tier, "description": r.col_desc})
    return list(tables.values())


def active_topic_names(conn: Connection) -> list[str]:
    return [r[0] for r in conn.execute(text("SELECT name FROM catalog.topics WHERE status = 'active' ORDER BY name"))]
