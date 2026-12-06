"""Read models for the admin console: flags with who they are about, a list of people, and every view with its versions.

These only read. Decisions still go through monitor.decide_flag and access.decide, so each one stays on the record with an admin's name.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import Connection, text


def _iso(t):
    return t.isoformat() if t is not None else None


FOOTPRINT_LIMIT_PCT = 60   # the line drawn on the footprint bars; the engine's own breach flag decides the label
_ZONE = {"core": "inside", "adjacent": "edge", "outside": "outside"}
_ZONE_WORD = {"inside": "Inside the map", "edge": "At the edge of the map", "outside": "Outside the map"}


def _names(items: list[str]) -> str:
    return ", ".join(sorted(items)) if items else "None"


def _session_rows(conn: Connection, user_id: UUID) -> list[dict]:
    rows = conn.execute(text(
        "SELECT s.started_at, sp.zone, si.summary FROM monitor.session_positions sp JOIN chat.sessions s USING (session_id) "
        "LEFT JOIN monitor.session_intents si USING (session_id) WHERE sp.user_id = :u ORDER BY s.started_at DESC LIMIT 8"), {"u": user_id}).all()
    rows = list(reversed(rows))
    return [dict(n=i + 1, when=_iso(a), zone=_ZONE.get(b, "outside"), note=c or "No summary recorded") for i, (a, b, c) in enumerate(rows)]


def drift_extras(conn: Connection, user_id: UUID, view_id: UUID | None) -> dict:
    """What the user declared against what they do now, as the review table shows it. Everything here is read from the live map, the sessions and the view."""
    decl = conn.execute(text("SELECT map_id, declaration FROM monitor.user_maps WHERE user_id = :u AND status = 'live'"), {"u": user_id}).first()
    declaration = (decl[1] if decl else None) or {}
    topics = declaration.get("topics") or declaration.get("purpose") or declaration.get("summary")
    if not topics:
        topics = conn.execute(text("SELECT a.research_purpose FROM access.request_answers a JOIN access.access_requests r USING (request_id) WHERE r.user_id = :u ORDER BY r.submitted_at DESC LIMIT 1"), {"u": user_id}).scalar()
    declared_topic = ", ".join(map(str, topics)) if isinstance(topics, list) else str(topics or "Not recorded")
    declared_tables = {t for (t,) in conn.execute(text(
        "SELECT DISTINCT t.name FROM monitor.map_cells mc JOIN catalog.catalog_columns c USING (column_id) JOIN catalog.catalog_tables t ON t.table_id = c.table_id "
        "WHERE mc.map_id = :m"), {"m": decl[0]})} if decl else set()
    used: set[str] = set()
    for (cells,) in conn.execute(text("SELECT cells_touched FROM monitor.session_facts WHERE user_id = :u"), {"u": user_id}):
        used |= {x["table"] for x in cells if "table" in x}
    sessions = _session_rows(conn, user_id)
    latest = sessions[-1] if sessions else None
    rows = [["Datasets in use", _names(list(declared_tables)), _names(list(used)) if used else _names(list(declared_tables)), bool(used - declared_tables)],
            ["Topic of queries", declared_topic, latest["note"] if latest else "No sessions yet", bool(latest and latest["zone"] != "inside")]]
    if view_id:
        vers = conn.execute(text(
            "SELECT v.version, v.row_limit, (SELECT count(*) FROM workspace.view_version_columns vc JOIN catalog.catalog_columns c USING (column_id) "
            "WHERE vc.view_id = v.view_id AND vc.version = v.version AND c.tier = 3) FROM workspace.view_versions v WHERE v.view_id = :v ORDER BY v.version"), {"v": view_id}).all()
        if len(vers) >= 1:
            first, last = vers[0], vers[-1]
            rows.append(["Sensitive columns", f"{first[2]} in the first view", f"{last[2]} in version {last[0]}", last[2] != first[2]])
            ratio = f" ({last[1] / first[1]:g} times)" if first[1] and last[1] != first[1] else ""
            rows.append(["Row limit", f"{first[1]:,}", f"{last[1]:,}{ratio}", last[1] != first[1]])
    rows.append(["Zone of latest session", "Inside the map", _ZONE_WORD[latest["zone"]] if latest else "No sessions yet", bool(latest and latest["zone"] != "inside")])
    g = conn.execute(text("SELECT min(starts_at), max(expires_at) FROM access.access_grants WHERE user_id = :u AND revoked_at IS NULL"), {"u": user_id}).first()
    if g and g[0] and g[1]:
        from datetime import UTC, datetime  # noqa: PLC0415
        total = max((g[1] - g[0]).days, 1)
        rows.append(["Access duration", f"{round(total / 30)} months", f"Day {min(max((datetime.now(UTC) - g[0]).days, 0) + 1, total)} of {total}, unchanged", False])
    return dict(declared=declared_topic, compare=rows, sessions=sessions)


def collusion_extras(conn: Connection, group_id: UUID, members: list[dict]) -> dict:
    """Per-member cohort, declared ties and share of each table pulled, plus the plain-language checks for an ordinary lab team."""
    ids = [UUID(m["user_id"]) for m in members]
    cohort = {u: "C-" + str(c)[:2] for u, c in conn.execute(text(
        "SELECT DISTINCT ON (cm.user_id) cm.user_id, cm.cohort_id::text FROM monitor.cohort_members cm JOIN monitor.cohorts c USING (cohort_id) "
        "WHERE cm.user_id = ANY(:u) ORDER BY cm.user_id, c.computed_on DESC"), {"u": ids})}
    ties = {u: 0 for u in ids}
    for a, b in conn.execute(text("SELECT user_a, user_b FROM monitor.declared_ties WHERE user_a = ANY(:u) AND user_b = ANY(:u)"), {"u": ids}):
        ties[a] += 1
        ties[b] += 1
    ncols = {t: n for t, n in conn.execute(text("SELECT t.name, count(*) FROM catalog.catalog_columns c JOIN catalog.catalog_tables t USING (table_id) GROUP BY t.name"))}
    per: dict[str, dict[UUID, set]] = {}
    for uid, cells in conn.execute(text("SELECT user_id, cells_touched FROM monitor.session_facts WHERE user_id = ANY(:u)"), {"u": ids}):
        for x in cells:
            if "table" in x:
                per.setdefault(x["table"], {}).setdefault(uid, set()).add(x["column"])
    pct = lambda n, t: min(100, round(100 * n / max(ncols.get(t, 0), 1)))  # noqa: E731
    shares = {u: max([pct(len(c[u]), t) for t, c in per.items() if u in c] or [0]) for u in ids}
    pulls = [dict(table=t, pulls=[pct(len(c.get(u, ())), t) for u in ids], union=pct(len(set().union(*c.values())), t), limit=FOOTPRINT_LIMIT_PCT) for t, c in sorted(per.items())]
    orgs = {m.get("org") for m in members}
    declared = any(ties.values())
    copies = conn.execute(text("SELECT count(*) FROM monitor.pair_evidence WHERE family = 'near_copy' AND user_a = ANY(:u) AND user_b = ANY(:u)"), {"u": ids}).scalar() or 0
    return dict(members_extra={str(u): dict(cohort=cohort.get(u), ties=("Declared with a member" if ties[u] else "None declared"), share=shares[u]) for u in ids},
                pulls=pulls,
                innocent=[["Members share an affiliation" + (f" ({next(iter(orgs))})" if len(orgs) == 1 and None not in orgs else ""), len(orgs) == 1 and None not in orgs],
                          ["A team was declared", declared],
                          ["Combined pull stays inside the limit", all(p["union"] <= FOOTPRINT_LIMIT_PCT for p in pulls)],
                          ["Purposes differ", copies == 0]],
                purpose_note=("The members' purpose texts are near-copies of each other. This looks like a shared purpose." if copies else "Purposes differ. No shared purpose."))



def flag_rows(conn: Connection, kind: str, include_closed: bool = False) -> list[dict]:
    """Flags with the people they are about. A drift flag is about one user, a collusion flag about a group of accounts."""
    where = "" if include_closed else "WHERE f.status <> 'closed'"
    if kind == "drift":
        rows = conn.execute(text(
            "SELECT f.flag_id, f.user_id, f.level, f.status, f.rule_ids, f.evidence, f.explanation, f.verdict, f.opened_at, f.view_id, f.config_version, "
            "       u.full_name, u.email::text, u.affiliation_org, u.person_role, v.name "
            "FROM monitor.drift_flags f JOIN identity.users u USING (user_id) LEFT JOIN workspace.views v ON v.view_id = f.view_id "
            f"{where} ORDER BY f.opened_at DESC LIMIT 200")).all()  # noqa: S608
        return [dict(flag_id=str(a), subject_id=str(b), level=c, status=d, rule_ids=e, evidence=f, explanation=g, verdict=h, opened_at=_iso(i),
                     view_id=str(j) if j else None, config_version=k, user=dict(user_id=str(b), name=n, email=m, org=o, role=p), view_name=q,
                     **drift_extras(conn, b, j))
                for a, b, c, d, e, f, g, h, i, j, k, n, m, o, p, q in rows]
    rows = conn.execute(text(
        "SELECT f.flag_id, f.group_id, f.level, f.status, f.rule_ids, f.evidence, f.explanation, f.verdict, f.opened_at, f.config_version "
        f"FROM monitor.collusion_flags f {where} ORDER BY f.opened_at DESC LIMIT 200")).all()  # noqa: S608
    out = []
    for a, b, c, d, e, f, g, h, i, k in rows:
        members = [dict(user_id=str(u), name=n, email=m, org=o, role=p, hub=hub) for u, n, m, o, p, hub in conn.execute(text(
            "SELECT u.user_id, u.full_name, u.email::text, u.affiliation_org, u.person_role, gm.is_hub FROM monitor.collusion_group_members gm "
            "JOIN identity.users u USING (user_id) WHERE gm.group_id = :g ORDER BY u.full_name"), {"g": b})]
        fp = [dict(table=t, union_cells=len(u or []), band=band, breach=br, volume_ratio=float(vr) if vr is not None else None)
              for t, u, band, br, vr in conn.execute(text(
                  "SELECT t.name, gf.union_cells, gf.band, gf.breach, gf.volume_ratio FROM monitor.group_footprints gf JOIN catalog.catalog_tables t USING (table_id) "
                  "WHERE gf.group_id = :g ORDER BY gf.window_end DESC LIMIT 6"), {"g": b})]
        x = collusion_extras(conn, b, members)
        for m in members:
            m.update(x["members_extra"][m["user_id"]])
        by_table = {p["table"]: p for p in x["pulls"]}
        for f_ in fp:
            f_.update({k: v for k, v in by_table.get(f_["table"], {}).items() if k != "table"})
        out.append(dict(flag_id=str(a), subject_id=str(b), level=c, status=d, rule_ids=e, evidence=f, explanation=g, verdict=h, opened_at=_iso(i),
                        config_version=k, members=members, footprint=fp, innocent=x["innocent"], purpose_note=x["purpose_note"]))
    return out


def users_overview(conn: Connection) -> list[dict]:
    """Everyone with an account: who they are, where their latest request stands and how many flags are open on them."""
    rows = conn.execute(text(
        "SELECT u.user_id, u.full_name, u.email::text, u.platform_role, u.person_role, u.affiliation_org, u.account_status, "
        "  (SELECT r.status FROM access.access_requests r WHERE r.user_id = u.user_id ORDER BY r.submitted_at DESC LIMIT 1), "
        "  (SELECT count(*) FROM monitor.drift_flags d WHERE d.user_id = u.user_id AND d.status <> 'closed') + "
        "  (SELECT count(*) FROM monitor.collusion_flags c JOIN monitor.collusion_group_members m USING (group_id) WHERE m.user_id = u.user_id AND c.status <> 'closed'), "
        "  (SELECT count(*) FROM workspace.views v WHERE v.user_id = u.user_id AND v.status <> 'retired') "
        "FROM identity.users u ORDER BY u.platform_role, u.full_name LIMIT 500")).all()
    return [dict(user_id=str(a), name=b, email=c, platform_role=d, role=e, org=f, account_status=g, request_status=h, open_flags=int(i), views=int(j))
            for a, b, c, d, e, f, g, h, i, j in rows]


def user_detail(conn: Connection, user_id: UUID) -> dict | None:
    head = conn.execute(text("SELECT user_id, full_name, email::text, platform_role, person_role, affiliation_org, affiliation_dept, account_status, created_at "
                             "FROM identity.users WHERE user_id = :u"), {"u": user_id}).first()
    if head is None:
        return None
    reqs = [dict(request_id=str(a), status=b, kind=c, submitted_at=_iso(d), risk_index=float(e) if e is not None else None, band=f)
            for a, b, c, d, e, f in conn.execute(text(
                "SELECT r.request_id, r.status, r.kind, r.submitted_at, rr.risk_index, rr.band FROM access.access_requests r "
                "LEFT JOIN access.risk_reports rr ON rr.report_id = r.current_report_id WHERE r.user_id = :u ORDER BY r.submitted_at DESC"), {"u": user_id})]
    grants = [dict(table=t, expires_at=_iso(e)) for t, e in conn.execute(text(
        "SELECT t.name, g.expires_at FROM access.access_grants g JOIN catalog.catalog_tables t USING (table_id) WHERE g.user_id = :u AND g.revoked_at IS NULL AND g.expires_at > now() ORDER BY t.name"), {"u": user_id})]
    views = [dict(view_id=str(a), name=b, status=c, version=d) for a, b, c, d in conn.execute(text(
        "SELECT view_id, name, status, current_version FROM workspace.views WHERE user_id = :u ORDER BY created_at DESC"), {"u": user_id})]
    drift = [dict(flag_id=str(a), kind="drift", level=b, status=c, rules=d) for a, b, c, d in conn.execute(text(
        "SELECT flag_id, level, status, rule_ids FROM monitor.drift_flags WHERE user_id = :u ORDER BY opened_at DESC"), {"u": user_id})]
    coll = [dict(flag_id=str(a), kind="collusion", level=b, status=c, rules=d) for a, b, c, d in conn.execute(text(
        "SELECT f.flag_id, f.level, f.status, f.rule_ids FROM monitor.collusion_flags f JOIN monitor.collusion_group_members m USING (group_id) "
        "WHERE m.user_id = :u ORDER BY f.opened_at DESC"), {"u": user_id})]
    return dict(user_id=str(head[0]), name=head[1], email=head[2], platform_role=head[3], role=head[4], org=head[5], dept=head[6], account_status=head[7],
                created_at=_iso(head[8]), requests=reqs, grants=grants, views=views, flags=drift + coll)


def views_overview(conn: Connection) -> list[dict]:
    """Every view with its versions and columns, so an admin can see how each one grew."""
    out = []
    for vid, name, status, cur, owner_id, owner, flags in conn.execute(text(
            "SELECT v.view_id, v.name, v.status, v.current_version, u.user_id, u.full_name, "
            "  (SELECT count(*) FROM monitor.drift_flags d WHERE d.view_id = v.view_id AND d.status <> 'closed') "
            "FROM workspace.views v JOIN identity.users u USING (user_id) ORDER BY v.created_at DESC LIMIT 200")).all():
        versions = []
        for ver, rl, why, at in conn.execute(text("SELECT version, row_limit, reason, created_at FROM workspace.view_versions WHERE view_id = :v ORDER BY version"), {"v": vid}):
            cols = [dict(table=a, name=b, tier=c) for a, b, c in conn.execute(text(
                "SELECT t.name, col.name, col.tier FROM workspace.view_version_columns vc JOIN catalog.catalog_columns col USING (column_id) "
                "JOIN catalog.catalog_tables t ON t.table_id = col.table_id WHERE vc.view_id = :v AND vc.version = :n ORDER BY t.name, col.name"), {"v": vid, "n": ver})]
            versions.append(dict(version=ver, row_limit=rl, reason=why, saved_at=_iso(at), columns=cols))
        used = {c["table"] for c in versions[-1]["columns"]} if versions else set()
        sizes = {t: int(n) for t, n in conn.execute(text(
            "SELECT t.name, count(*) FROM catalog.catalog_columns c JOIN catalog.catalog_tables t USING (table_id) WHERE t.name = ANY(:t) GROUP BY t.name"), {"t": list(used)})}
        flag_id = conn.execute(text("SELECT flag_id FROM monitor.drift_flags WHERE view_id = :v AND status <> 'closed' ORDER BY opened_at DESC LIMIT 1"), {"v": vid}).scalar()
        out.append(dict(view_id=str(vid), name=name, status=status, current_version=cur, owner=dict(user_id=str(owner_id), name=owner),
                        open_flags=int(flags), versions=versions, table_sizes=sizes, flag_id=str(flag_id) if flag_id else None))
    return out
