"""The collusion engine's database side (collusion design sections 3, 4, 7 and 9 to 11).

Loops: the event loop lives in `collusion_capture` (relay, near copy, identifiers). The batch loop here generates candidate pairs,
scores evidence families, builds groups, keeps the footprint ledger, runs rules C1-C10 and updates monitor windows. The nightly loop
rebuilds signatures and cohorts, refreshes identifier statistics and expires old rows.

Own assumptions, not in the design: the volume check (4.2) counts the rows a member pulled from a table as the `rows` of every
`sql.run` audit row that touched the table, and counts a volume breach as a footprint breach on its own (the design's wording is
"a breach needs V_G of at least 1.0 while every member is below 0.8"); shadow mode (14.3) re-evaluates the groups the live version
built, under the shadow version's thresholds, and compares levels; a new group that fires two opening rules at once starts at medium
(the state table has no row for it); flags of merged groups move to the kept group and the lower one is closed with a note.
"""
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sluice_core.logs import get_logger
from sluice_monitoring import collusion as C
from sqlalchemy import Connection, text

from . import near_copy
from .access import _audit
from .collusion_capture import PRIORITY, ensure_candidate, pair_of

OPEN = ("open", "monitoring", "in_review")
log = get_logger("collusion")


def live_config(conn: Connection) -> tuple[int, dict]:
    row = conn.execute(text("SELECT version, config FROM monitor.collusion_config WHERE status = 'live'")).first()
    if row is None:   # a fresh database has no rule set; flags point at a config version by foreign key, so make version 1 (all defaults) now
        conn.execute(text("INSERT INTO monitor.collusion_config (version, status, config) SELECT coalesce(max(version), 0) + 1, 'live', '{}'::jsonb FROM monitor.collusion_config ON CONFLICT DO NOTHING"))
        row = conn.execute(text("SELECT version, config FROM monitor.collusion_config WHERE status = 'live'")).first()
    return (row[0], {**C.DEFAULT_CONFIG, **(row[1] or {})}) if row else (0, dict(C.DEFAULT_CONFIG))


def ensure_group(conn: Connection, user_ids: list[UUID], hub: UUID | None = None) -> UUID:
    """One group per exact member set. Asking again for the same members returns the same group."""
    members = sorted(set(user_ids))
    found = conn.execute(text(
        "SELECT group_id FROM monitor.collusion_group_members GROUP BY group_id "
        "HAVING array_agg(user_id ORDER BY user_id) = CAST(:m AS uuid[])"), {"m": members}).scalar()
    if found:
        return found
    gid = conn.execute(text("INSERT INTO monitor.collusion_groups (hub_user_id) VALUES (:h) RETURNING group_id"), {"h": hub}).scalar()
    for u in members:
        conn.execute(text("INSERT INTO monitor.collusion_group_members (group_id, user_id, is_hub) VALUES (:g, :u, :h)"), {"g": gid, "u": u, "h": u == hub})
    return gid


# ---- nightly loop: signatures, cohorts, identifier stats, retention (sections 3, 5.2, 16.4) ----------------------------------

def rebuild_signatures(conn: Connection, now: datetime) -> int:
    """Topics = core topics of the live map. Cells = cells in the user's saved views plus cells touched in the last 28 days."""
    n = 0
    for uid, mid in conn.execute(text("SELECT user_id, map_id FROM monitor.user_maps WHERE status = 'live'")).all():
        topics = [r[0] for r in conn.execute(text("SELECT topic_id FROM monitor.map_topics WHERE map_id = :m AND zone = 'core' ORDER BY 1"), {"m": mid})]
        cells = {r[0] for r in conn.execute(text(
            "SELECT vvc.column_id FROM workspace.view_version_columns vvc JOIN workspace.views v ON v.view_id = vvc.view_id AND v.current_version = vvc.version WHERE v.user_id = :u"), {"u": uid})}
        cells |= {r[0] for r in conn.execute(text(
            "SELECT DISTINCT se.ref_id FROM monitor.session_entries se JOIN chat.sessions s USING (session_id) WHERE se.user_id = :u AND se.kind = 'cell' AND s.started_at > :c"),
            {"u": uid, "c": now - timedelta(days=28)})}
        conn.execute(text("INSERT INTO monitor.signatures (user_id, map_id, topic_ids, column_ids, computed_at) VALUES (:u, :m, :t, :c, :n) "
                          "ON CONFLICT (user_id, map_id) DO UPDATE SET topic_ids = EXCLUDED.topic_ids, column_ids = EXCLUDED.column_ids, computed_at = EXCLUDED.computed_at"),
                     {"u": uid, "m": mid, "t": topics, "c": sorted(cells, key=str), "n": now})
        n += 1
    return n


def _signatures(conn: Connection) -> dict[str, tuple[frozenset, frozenset]]:
    return {str(u): (frozenset(map(str, t)), frozenset(map(str, c))) for u, t, c in conn.execute(text(
        "SELECT sg.user_id, sg.topic_ids, sg.column_ids FROM monitor.signatures sg JOIN monitor.user_maps m USING (map_id) WHERE m.status = 'live'"))}


def rebuild_cohorts(conn: Connection, now: datetime, cfg: dict) -> int:
    ties = {(str(a), str(b)) for a, b in conn.execute(text("SELECT user_a, user_b FROM monitor.declared_ties"))}
    cohorts = C.build_cohorts(_signatures(conn), cfg, ties)
    conn.execute(text("DELETE FROM monitor.cohort_members WHERE cohort_id IN (SELECT cohort_id FROM monitor.cohorts WHERE computed_on = :d)"), {"d": now.date()})
    conn.execute(text("DELETE FROM monitor.cohorts WHERE computed_on = :d"), {"d": now.date()})
    for members in cohorts:
        cid = conn.execute(text("INSERT INTO monitor.cohorts (computed_on) VALUES (:d) RETURNING cohort_id"), {"d": now.date()}).scalar()
        for u in sorted(members):
            conn.execute(text("INSERT INTO monitor.cohort_members (cohort_id, user_id) VALUES (:c, :u)"), {"c": cid, "u": UUID(u)})
    return len(cohorts)


def refresh_identifier_stats(conn: Connection, now: datetime, cfg: dict) -> int:
    conn.execute(text("DELETE FROM monitor.identifier_stats"))
    return conn.execute(text(
        "INSERT INTO monitor.identifier_stats (kind, id_hash, hash_key_version, account_count, last_seen) "
        "SELECT kind, id_hash, hash_key_version, count(DISTINCT user_id), max(last_seen) FROM monitor.identifiers WHERE last_seen > :c GROUP BY kind, id_hash, hash_key_version"),
        {"c": now - timedelta(days=cfg["identity_days"])}).rowcount


def expire(conn: Connection, now: datetime) -> dict:
    """Retention (section 16.4, proposed): identifiers 30 days after last seen, terms 90 days, rejected-request vectors 30 days (in Qdrant), pairs 90
    days after update, evidence 12 months. Relay terms in plain text are replaced by their hashes after 90 days."""
    import hashlib  # noqa: PLC0415
    out = {}
    out["identifiers"] = conn.execute(text("DELETE FROM monitor.identifiers WHERE last_seen < :c"), {"c": now - timedelta(days=30)}).rowcount
    out["terms"] = conn.execute(text("DELETE FROM monitor.reply_terms WHERE first_at < :c"), {"c": now - timedelta(days=90)}).rowcount
    out["terms"] += conn.execute(text("DELETE FROM monitor.question_terms WHERE first_at < :c"), {"c": now - timedelta(days=90)}).rowcount
    hashed = 0
    for eid, d in conn.execute(text("SELECT evidence_id, detail FROM monitor.pair_evidence WHERE family = 'relay' AND terms_hashed_at IS NULL AND created_at < :c"), {"c": now - timedelta(days=90)}).all():
        d["terms"] = [hashlib.sha256(t.encode()).hexdigest()[:16] for t in d.get("terms", [])]
        conn.execute(text("UPDATE monitor.pair_evidence SET detail = CAST(:d AS jsonb), terms_hashed_at = :n WHERE evidence_id = :e"), {"d": json.dumps(d), "n": now, "e": eid})
        hashed += 1
    out["terms_hashed"] = hashed
    out["evidence"] = conn.execute(text("DELETE FROM monitor.pair_evidence WHERE created_at < :c"), {"c": now - timedelta(days=365)}).rowcount
    if (idx := near_copy.current()) is not None:
        try:
            idx.expire(now - timedelta(days=30))
        except Exception:  # noqa: BLE001
            log.warn("qdrant expiry failed: it will be retried tomorrow")
    log.db("retention applied", **out)
    return out


def nightly(conn: Connection, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    _, cfg = live_config(conn)
    log.step("nightly loop: rebuilding signatures, cohorts and identifier stats, then expiring old rows")
    out = {"signatures": rebuild_signatures(conn, now), "cohorts": rebuild_cohorts(conn, now, cfg), "identifiers": refresh_identifier_stats(conn, now, cfg), "expired": expire(conn, now)}
    log.db("nightly loop finished", **{k: v for k, v in out.items() if k != "expired"}, expired=sum(out["expired"].values()))
    return out


# ---- batch loop part 1: candidate pairs (section 4.6) ------------------------------------------------------------------------

def _window_cells(conn: Connection, since: datetime) -> dict[tuple[UUID, str], list[tuple[str, int]]]:
    """(user, table) -> (column, tier) pairs touched since `since`."""
    out: dict[tuple[UUID, str], set[tuple[str, int]]] = {}
    for uid, cells in conn.execute(text("SELECT sf.user_id, sf.cells_touched FROM monitor.session_facts sf JOIN chat.sessions s USING (session_id) WHERE s.started_at > :c"), {"c": since}):
        for x in cells:
            if "table" in x:
                out.setdefault((uid, x["table"]), set()).add((x["column"], int(x["tier"])))
    return {k: sorted(v) for k, v in out.items()}


def generate_candidates(conn: Connection, now: datetime, cfg: dict) -> int:
    """Every rule, then at most `candidate_cap` new candidates per account per day, in priority order and then by user id."""
    want: dict[tuple[UUID, UUID], str] = {}

    def add(a, b, rule):
        if a == b:
            return
        k = pair_of(a, b)
        if k not in want or PRIORITY.index(rule) < PRIORITY.index(want[k]):
            want[k] = rule
    for a, b in conn.execute(text("SELECT user_a, user_b FROM monitor.pair_evidence WHERE family = 'relay' GROUP BY 1, 2")):
        add(a, b, "P4")
    for kind, h in conn.execute(text("SELECT kind, id_hash FROM monitor.identifier_stats WHERE account_count BETWEEN 2 AND :m"), {"m": cfg["id_max"]}):
        users = sorted(r[0] for r in conn.execute(text("SELECT user_id FROM monitor.identifiers WHERE kind = :k AND id_hash = :h"), {"k": kind, "h": h}))
        for i, a in enumerate(users):
            for b in users[i + 1:]:
                add(a, b, "P3")
    for a, b in conn.execute(text("SELECT user_a, user_b FROM monitor.pair_evidence WHERE family = 'near_copy' GROUP BY 1, 2")):
        add(a, b, "P5")
    cells = _window_cells(conn, now - timedelta(days=cfg["footprint_days"]))
    by_table: dict[str, list[UUID]] = {}
    for (u, t), cs in cells.items():
        if any(tier == 2 for _, tier in cs):
            by_table.setdefault(t, []).append(u)
    for users in by_table.values():
        users = sorted(users, key=str)
        for i, a in enumerate(users):
            for b in users[i + 1:]:
                add(a, b, "P6")
    for a, b in conn.execute(text("SELECT user_a, user_b FROM monitor.declared_ties")):
        add(a, b, "P2")
    cohort_members: dict[UUID, list[UUID]] = {}
    for cid, u in conn.execute(text("SELECT cohort_id, user_id FROM monitor.cohort_members cm JOIN monitor.cohorts c USING (cohort_id) "
                                    "WHERE c.computed_on = (SELECT max(computed_on) FROM monitor.cohorts)")):
        cohort_members.setdefault(cid, []).append(u)
    for users in cohort_members.values():
        users = sorted(users, key=str)
        for i, a in enumerate(users):
            for b in users[i + 1:]:
                add(a, b, "P1")
    for a, b in _movement_pairs(conn, now, cfg):
        add(a, b, "P7")
    made: dict[UUID, int] = {}
    for u, n in conn.execute(text("SELECT u, count(*) FROM (SELECT user_a AS u FROM monitor.candidate_pairs WHERE created_at > :c UNION ALL SELECT user_b FROM monitor.candidate_pairs WHERE created_at > :c) x GROUP BY u"), {"c": now - timedelta(days=1)}):
        made[u] = n
    new = 0
    for (a, b), rule in sorted(want.items(), key=lambda kv: (PRIORITY.index(kv[1]), str(kv[0][0]), str(kv[0][1]))):
        exists = conn.execute(text("SELECT 1 FROM monitor.candidate_pairs WHERE user_a = :a AND user_b = :b"), {"a": a, "b": b}).first()
        if not exists and (made.get(a, 0) >= cfg["candidate_cap"] or made.get(b, 0) >= cfg["candidate_cap"]):
            continue
        ensure_candidate(conn, a, b, rule)
        if not exists:
            new += 1
            made[a] = made.get(a, 0) + 1
            made[b] = made.get(b, 0) + 1
    log.step("candidate pairs generated", wanted=len(want), new=new, cap_per_account=cfg["candidate_cap"])
    return new


# ---- movement signals (section 4.8, context only) ---------------------------------------------------------------------------

def _entries_outside(conn: Connection, since: datetime) -> dict[UUID, list[tuple[str, float]]]:
    out: dict[UUID, list[tuple[str, float]]] = {}
    for u, kind, ref, at in conn.execute(text("SELECT se.user_id, se.kind, se.ref_id, s.started_at FROM monitor.session_entries se JOIN chat.sessions s USING (session_id) "
                                              "WHERE se.zone <> 'core' AND se.first_for_user AND s.started_at > :c"), {"c": since}):
        out.setdefault(u, []).append((f"{kind}:{ref}", at.timestamp() / 3600))
    return out


def _close_pairs(conn: Connection, users: list[UUID], cfg: dict) -> list[tuple[UUID, UUID]]:
    sigs = _signatures(conn)
    expected = {(a, b) for a, b in conn.execute(text("SELECT user_a, user_b FROM monitor.declared_ties"))}
    same_cohort: set[tuple[UUID, UUID]] = set()
    members: dict[UUID, list[UUID]] = {}
    for cid, u in conn.execute(text("SELECT cohort_id, user_id FROM monitor.cohort_members cm JOIN monitor.cohorts c USING (cohort_id) WHERE c.computed_on = (SELECT max(computed_on) FROM monitor.cohorts)")):
        members.setdefault(cid, []).append(u)
    for ms in members.values():
        same_cohort |= {pair_of(a, b) for a in ms for b in ms if a != b}
    out = []
    for i, a in enumerate(users):
        for b in users[i + 1:]:
            if str(a) in sigs and str(b) in sigs and C.similarity(sigs[str(a)], sigs[str(b)], cfg) >= cfg["t_cohort"]:
                out.append((a, b, pair_of(a, b) in expected or pair_of(a, b) in same_cohort))
    return out


def movement_between(conn: Connection, a: UUID, b: UUID, since: datetime, cfg: dict) -> dict | None:
    ent = _entries_outside(conn, since)
    h = C.movement_hits(ent.get(a, []), ent.get(b, []), cfg)
    return h if (h["co_movement"] or h["lead_follow"] or h["complementary_split"]) else None


def _movement_pairs(conn: Connection, now: datetime, cfg: dict) -> list[tuple[UUID, UUID]]:
    since = now - timedelta(days=cfg["m_days"])
    ent = _entries_outside(conn, since)
    users = sorted(ent, key=str)
    out = []
    for a, b, expected in _close_pairs(conn, users, cfg):
        h = C.movement_hits(ent[a], ent[b], cfg)
        if not expected and (h["co_movement"] or h["lead_follow"] or h["complementary_split"]):
            out.append((a, b))
    return out


# ---- batch loop part 2: footprints, pair evidence, strong edges (sections 4.2, 4.3, 4.5) ----------------------------------------

def _max_p(conn: Connection, users: list[UUID], since: datetime) -> int:
    return conn.execute(text("SELECT coalesce(max(sp.p_value), 1) FROM monitor.session_positions sp JOIN chat.sessions s USING (session_id) "
                             "WHERE sp.user_id = ANY(:u) AND s.started_at > :c"), {"u": users, "c": since}).scalar()


def _rows_and_limits(conn: Connection, users: list[UUID], since: datetime) -> tuple[dict[tuple[UUID, str], int], dict[tuple[UUID, str], int | None]]:
    """Rows each member pulled per table since `since` (from sql.run audit rows), and each member's pull limit per table."""
    rows: dict[tuple[UUID, str], int] = {}
    for uid, d in conn.execute(text("SELECT actor_id, detail FROM platform.audit_log WHERE action = 'sql.run' AND actor_id = ANY(:u) AND at > :s"), {"u": users, "s": since}):
        for t in d.get("tables", []):
            rows[(uid, t)] = rows.get((uid, t), 0) + int(d.get("rows", 0))
    limits = {(u, t): lim for u, t, lim in conn.execute(text(
        "SELECT g.user_id, ct.name, g.pull_limit_rows FROM access.access_grants g JOIN catalog.catalog_tables ct USING (table_id) "
        "WHERE g.user_id = ANY(:u) AND g.revoked_at IS NULL"), {"u": users})}
    return rows, limits


def group_footprints(conn: Connection, users: list[UUID], now: datetime, cfg: dict) -> list[dict]:
    """Per dataset (table) over the last footprint_days: the union of the members' cells against each member's own band."""
    since = now - timedelta(days=cfg["footprint_days"])
    cells = _window_cells(conn, since)
    tables = sorted({t for (u, t) in cells if u in users})
    pulled, limits = _rows_and_limits(conn, users, since)
    out = []
    for t in tables:
        own = {u: cells[(u, t)] for u in users if (u, t) in cells}
        union = sorted({c for v in own.values() for c in v})
        p_group = _max_p(conn, list(own), since)
        fp = C.footprint(union, p_group, cfg["risky_combinations"])
        bands = {str(u): C.footprint(v, _max_p(conn, [u], since), cfg["risky_combinations"])["band"] for u, v in own.items()}
        sens = len(own) >= 2 and C.is_breach(fp["band"], list(bands.values()))
        ratio, vol = C.volume_check({str(u): pulled.get((u, t), 0) for u in own}, {str(u): limits.get((u, t)) for u in own}) if len(own) >= 2 else (None, False)
        out.append({"table": t, **fp, "union": [c for c, _ in union], "member_bands": bands, "members": len(own),
                    "sensitivity_breach": sens, "volume_ratio": ratio, "volume_breach": vol, "breach": sens or vol})
        if sens or vol:
            log.decision("footprint BREACH: the group together crosses what no member crossed alone", table=t, band=fp["band"], T=fp["T"],
                         member_bands=bands, sensitivity=sens, volume=vol, volume_ratio=ratio)
        else:
            log.step("footprint checked", table=t, band=fp["band"], T=fp["T"], members=len(own), volume_check="on" if ratio is not None else "off (no pull limits)")
    return out


def score_pairs(conn: Connection, now: datetime, cfg: dict, version: int) -> int:
    """Identity and footprint evidence for candidate pairs, then each pair's families and strong-edge flag."""
    from .collusion_capture import add_evidence  # noqa: PLC0415
    since = now - timedelta(days=cfg["edge_ttl_days"])
    pairs = conn.execute(text("SELECT user_a, user_b FROM monitor.candidate_pairs ORDER BY 1, 2")).all()
    stats = {(k, h): n for k, h, n in conn.execute(text("SELECT kind, id_hash, account_count FROM monitor.identifier_stats"))}
    strong = 0
    for a, b in pairs:
        have = {(f, d.get("key"), d.get("table")) for f, d in conn.execute(text("SELECT family, detail FROM monitor.pair_evidence WHERE user_a = :a AND user_b = :b AND created_at > :c"), {"a": a, "b": b, "c": since})}
        for kind, h in conn.execute(text("SELECT i.kind, i.id_hash FROM monitor.identifiers i JOIN monitor.identifiers j USING (kind, id_hash) WHERE i.user_id = :a AND j.user_id = :b"), {"a": a, "b": b}):
            if stats.get((kind, h), 99) <= cfg["id_max"] and ("identity", f"{kind}:{h[:12]}", None) not in have:
                add_evidence(conn, a, b, "identity", "hard" if kind in ("client_key", "device") else "weak", {"key": f"{kind}:{h[:12]}", "kind": kind}, version, now, "P3")
                log.step("identity evidence added", pair=f"{str(a)[:8]}~{str(b)[:8]}", kind=kind, strength="hard" if kind in ("client_key", "device") else "weak")
        for fp in group_footprints(conn, [a, b], now, cfg):
            if fp["breach"] and ("footprint", None, fp["table"]) not in have:
                add_evidence(conn, a, b, "footprint", "hard", {"table": fp["table"], "union": fp["union"], "band": fp["band"], "member_bands": fp["member_bands"], "T": fp["T"]}, version, now)
        fams: dict[str, str] = {}
        rank = {"weak": 0, "strong": 1, "hard": 2}
        for f, s in conn.execute(text("SELECT family, strength FROM monitor.pair_evidence WHERE user_a = :a AND user_b = :b AND created_at > :c"), {"a": a, "b": b, "c": since}):
            if f not in fams or rank[s] > rank[fams[f]]:
                fams[f] = s
        if fams.get("relay") == "weak":                # distinct terms across rows make strong relay
            terms = {t for (d,) in conn.execute(text("SELECT detail FROM monitor.pair_evidence WHERE user_a = :a AND user_b = :b AND family = 'relay' AND created_at > :c"), {"a": a, "b": b, "c": since}) for t in d.get("terms", [])}
            if len(terms) >= 2:
                fams["relay"] = "strong"
        st = C.edge_state(fams)
        conn.execute(text("INSERT INTO monitor.pair_state (user_a, user_b, state, strong_edge, updated_at) VALUES (:a, :b, CAST(:s AS jsonb), :e, :n) "
                          "ON CONFLICT (user_a, user_b) DO UPDATE SET state = EXCLUDED.state, strong_edge = EXCLUDED.strong_edge, updated_at = EXCLUDED.updated_at"),
                     {"a": a, "b": b, "s": json.dumps({**st, "strengths": fams}), "e": st["strong"], "n": now})
        strong += st["strong"]
        if st["strong"]:
            log.decision("strong edge between two accounts", pair=f"{str(a)[:8]}~{str(b)[:8]}", families=st["families"], hard=st["hard"])
    log.step("pairs scored", pairs=len(pairs), strong_edges=strong)
    return strong


# ---- batch loop part 3: groups (section 10.1) --------------------------------------------------------------------------------

def build_groups(conn: Connection, now: datetime, cfg: dict) -> dict:
    edges = [(str(a), str(b), bool(s.get("hard"))) for a, b, s in conn.execute(text("SELECT user_a, user_b, state FROM monitor.pair_state WHERE strong_edge"))]
    prev: dict[str, set[str]] = {}
    for g, u in conn.execute(text("SELECT group_id, user_id FROM monitor.collusion_group_members")):
        prev.setdefault(str(g), set()).add(str(u))
    results = C.build_groups(edges, cfg, prev)
    kept: set[str] = set()
    created = 0
    for r in results:
        gid = UUID(r.group_id) if r.group_id else conn.execute(text("INSERT INTO monitor.collusion_groups DEFAULT VALUES RETURNING group_id")).scalar()
        created += r.group_id is None
        kept.add(str(gid))
        conn.execute(text("DELETE FROM monitor.collusion_group_members WHERE group_id = :g"), {"g": gid})
        for u in sorted(r.members):
            conn.execute(text("INSERT INTO monitor.collusion_group_members (group_id, user_id, is_hub) VALUES (:g, :u, :h)"), {"g": gid, "u": UUID(u), "h": u in r.hubs})
        conn.execute(text("UPDATE monitor.collusion_groups SET updated_at = :n, hub_user_id = :h WHERE group_id = :g"), {"n": now, "g": gid, "h": UUID(sorted(r.hubs)[0]) if r.hubs else None})
    dissolved = 0
    for g in set(prev) - kept:
        best = max(((len(prev[g] & r.members), r) for r in results), key=lambda x: x[0], default=(0, None))
        if best[0] and best[1] is not None:
            gid = conn.execute(text("SELECT group_id FROM monitor.collusion_group_members WHERE user_id = ANY(:u) GROUP BY group_id ORDER BY count(*) DESC LIMIT 1"), {"u": [UUID(x) for x in best[1].members]}).scalar()
            if gid and str(gid) != g:
                _merge_flag(conn, UUID(g), gid, now)
        conn.execute(text("DELETE FROM monitor.collusion_group_members WHERE group_id = :g"), {"g": UUID(g)})
        dissolved += 1
    log.step("groups built from strong edges", edges=len(edges), groups=len(results), created=created, dissolved=dissolved,
             oversize=sum(1 for r in results if r.oversize))
    return {"groups": len(results), "created": created, "dissolved": dissolved}


def _merge_flag(conn: Connection, old: UUID, new: UUID, now: datetime) -> None:
    """When groups merge, their flags merge into the one with the higher level (11.1)."""
    a = conn.execute(text("SELECT flag_id, level FROM monitor.collusion_flags WHERE group_id = :g AND status = ANY(:o)"), {"g": old, "o": list(OPEN)}).first()
    if a is None:
        return
    b = conn.execute(text("SELECT flag_id, level FROM monitor.collusion_flags WHERE group_id = :g AND status = ANY(:o)"), {"g": new, "o": list(OPEN)}).first()
    if b is None:
        conn.execute(text("UPDATE monitor.collusion_flags SET group_id = :n WHERE flag_id = :f"), {"n": new, "f": a[0]})
        conn.execute(text("UPDATE monitor.collusion_windows SET group_id = :n WHERE flag_id = :f"), {"n": new, "f": a[0]})
        return
    keep, drop = (a, b) if C.LEVEL_RANK[a[1]] > C.LEVEL_RANK[b[1]] else (b, a)
    log.decision("two groups merged: their flags merge into the higher level", kept=str(keep[0]), closed=str(drop[0]), level=max(a[1], b[1], key=lambda x: C.LEVEL_RANK[x]))
    conn.execute(text("UPDATE monitor.collusion_flags SET group_id = :n, merged_from = :d WHERE flag_id = :k"), {"n": new, "d": drop[0], "k": keep[0]})
    conn.execute(text("UPDATE monitor.collusion_windows SET group_id = :n, ends_at = greatest(ends_at, (SELECT max(ends_at) FROM monitor.collusion_windows WHERE flag_id = :d)) WHERE flag_id = :k"), {"n": new, "d": drop[0], "k": keep[0]})
    conn.execute(text("UPDATE monitor.collusion_windows SET status = 'clean' WHERE flag_id = :d AND status = 'active'"), {"d": drop[0]})
    conn.execute(text("UPDATE monitor.collusion_flags SET status = 'closed', closed_at = :n, evidence = evidence || CAST(:e AS jsonb) WHERE flag_id = :d"),
                 {"n": now, "e": json.dumps([{"kind": "merged", "text": "Merged into another group's flag.", "refs": {"into": str(keep[0])}}]), "d": drop[0]})


# ---- batch loop part 4: rules, state machine, windows (sections 10 and 11) ---------------------------------------------------

def _number(conn: Connection, flag_id: UUID) -> None:
    conn.execute(text(
        "UPDATE monitor.collusion_flags SET evidence = (SELECT coalesce(jsonb_agg(jsonb_set(e, '{id}', to_jsonb('E' || n::text)) ORDER BY n), '[]') "
        "FROM jsonb_array_elements(evidence) WITH ORDINALITY AS t(e, n)) WHERE flag_id = :f"), {"f": flag_id})


def _item(kind: str, body: str, refs: dict) -> str:
    return json.dumps([{"kind": kind, "text": body, "refs": refs}], default=str)


def _group_evidence(conn: Connection, members: list[UUID], cfg: dict, now: datetime) -> tuple[C.GroupEvidence, dict]:
    since = now - timedelta(days=cfg["edge_ttl_days"])
    fams: set[str] = set()
    strong_relay = hard_id = two = False
    for _u1, _u2, st in conn.execute(text("SELECT user_a, user_b, state FROM monitor.pair_state WHERE user_a = ANY(:m) AND user_b = ANY(:m)"), {"m": members}):
        strengths = st.get("strengths", {})
        fams |= {f for f in strengths if f in C.PRIMARY}
        strong_relay |= strengths.get("relay") == "strong"
        hard_id |= strengths.get("identity") == "hard"
        two |= bool(st.get("two_nonhard")) and bool(st.get("strong"))
    fp = group_footprints(conn, members, now, cfg)
    breach = any(x["breach"] for x in fp)
    if breach:
        fams.add("footprint")
    return C.GroupEvidence(strong_relay, hard_id, frozenset(fams), two, breach), {"footprints": fp, "families": sorted(fams), "since": since.isoformat()}


def _write_ledger(conn: Connection, group_id: UUID, fps: list[dict], now: datetime, cfg: dict) -> None:
    conn.execute(text("DELETE FROM monitor.group_footprints WHERE group_id = :g AND created_at::date = :d"), {"g": group_id, "d": now.date()})
    for f in fps:
        tid = conn.execute(text("SELECT table_id FROM catalog.catalog_tables WHERE name = :n"), {"n": f["table"]}).scalar()
        if tid:
            conn.execute(text("INSERT INTO monitor.group_footprints (group_id, table_id, window_start, window_end, union_cells, s_value, p_value, r_value, threat, band, member_bands, breach, created_at, volume_ratio, volume_breach) "
                              "VALUES (:g, :t, :ws, :we, CAST(:u AS jsonb), :s, :p, :r, :th, :b, CAST(:mb AS jsonb), :br, :n, :vr, :vb)"),
                         {"g": group_id, "t": tid, "ws": now - timedelta(days=cfg["footprint_days"]), "we": now, "u": json.dumps(f["union"]), "s": f["S"], "p": f["P"], "r": f["R"],
                          "th": f["T"], "b": f["band"], "mb": json.dumps(f["member_bands"]), "br": f["breach"], "n": now,
                          "vr": f.get("volume_ratio"), "vb": f.get("volume_breach", False)})


def _drift_items(conn: Connection, user: UUID, since: datetime) -> set[str]:
    items = {f"topic:{r[0]}" for r in conn.execute(text("SELECT se.ref_id FROM monitor.session_entries se JOIN chat.sessions s USING (session_id) WHERE se.user_id = :u AND se.kind = 'topic' AND se.first_for_user AND s.started_at > :c"), {"u": user, "c": since})}
    for (cols,) in conn.execute(text("SELECT vce.columns_added FROM monitor.view_change_events vce JOIN workspace.views v USING (view_id) WHERE v.user_id = :u AND vce.created_at > :c"), {"u": user, "c": since}):
        items |= {f"cell:{c}" for c in cols}
    return items


def booster_hits(conn: Connection, members: list[UUID], since: datetime, cfg: dict) -> dict:
    """Drift match (a member's drift flag is medium or above and another member shows the same new topic or added cell) and the
    movement signals. Both only raise a flag that primary evidence already opened (rule C8)."""
    drift = 0
    flagged = [r[0] for r in conn.execute(text("SELECT DISTINCT user_id FROM monitor.drift_flags WHERE user_id = ANY(:m) AND status = ANY(:o) AND level IN ('medium','high')"), {"m": members, "o": ["open", "monitoring", "in_review"]})]
    for m in flagged:
        mine = _drift_items(conn, m, since)
        for other in members:
            if other != m:
                drift += len(mine & _drift_items(conn, other, since))
    move = 0
    for a, b, expected in _close_pairs(conn, sorted(members, key=str), cfg):
        h = movement_between(conn, a, b, since, cfg)
        if h and not expected:
            move += len(h["co_movement"]) + len(h["lead_follow"]) + int(h["complementary_split"])
    return {"drift_match": drift, "movement": move, "total": drift + move}


def _window_counters(conn: Connection, flag_id: UUID, members: list[UUID], ev: C.GroupEvidence, cfg: dict, now: datetime):
    w = conn.execute(text("SELECT window_id, started_at, ends_at, counters, extended FROM monitor.collusion_windows WHERE flag_id = :f AND status = 'active' FOR UPDATE"), {"f": flag_id}).first()
    if w is None:
        return None, C.WindowCounters(False)
    wid, started, ends, base, extended = w
    base_fams = set(base.get("base_families", []))
    sessions_now = {str(x) for (d,) in conn.execute(text("SELECT detail FROM monitor.pair_evidence WHERE family = 'relay' AND user_a = ANY(:m) AND user_b = ANY(:m) AND created_at > :s"), {"m": members, "s": started}) for x in d.get("sessions", [])}
    hard = conn.execute(text("SELECT count(*) FROM monitor.pair_evidence WHERE user_a = ANY(:m) AND user_b = ANY(:m) AND created_at > :s AND (strength = 'hard' OR (family = 'relay' AND strength = 'strong'))"), {"m": members, "s": started}).scalar()
    hard += int(ev.breach and not base.get("base_breach", False))
    boost = booster_hits(conn, members, started, cfg)["total"]
    wc = C.WindowCounters(True, len(set(ev.families) - base_fams), len(sessions_now - set(base.get("base_sessions", []))), boost, hard)
    return (wid, started, ends, extended), wc


def evaluate_groups(conn: Connection, now: datetime, version: int, cfg: dict, judge_fn=None, explain_fn=None) -> dict:
    out = {"opened": 0, "changed": 0, "closed": 0, "extended": 0}
    for (gid,) in conn.execute(text("SELECT DISTINCT group_id FROM monitor.collusion_group_members ORDER BY 1")).all():
        members = [r[0] for r in conn.execute(text("SELECT user_id FROM monitor.collusion_group_members WHERE group_id = :g ORDER BY 1"), {"g": gid})]
        ev, info = _group_evidence(conn, members, cfg, now)
        _write_ledger(conn, gid, info["footprints"], now, cfg)
        flag = conn.execute(text("SELECT flag_id, status, level, rule_ids FROM monitor.collusion_flags WHERE group_id = :g AND status = ANY(:o) ORDER BY opened_at DESC LIMIT 1 FOR UPDATE"), {"g": gid, "o": list(OPEN)}).first()
        win, wc = _window_counters(conn, flag[0], members, ev, cfg, now) if flag else (None, C.WindowCounters(False))
        new_level, fired = C.evaluate(ev, flag[2] if flag else None, wc)
        if fired:
            log.tool("collusion_rules", "rules evaluated", group=str(gid)[:8], members=len(members), fired=fired, families=info["families"], breach=ev.breach,
                     current_level=flag[2] if flag else "none", window=bool(win))
        status, level, rules = C.advance(flag[1] if flag else None, flag[2] if flag else None, fired, new_level)
        change = None
        if status is not None and rules:
            body = f"Rules {', '.join(rules)} fired. Evidence families: {', '.join(info['families']) or 'none'}. Members: {len(members)}."
            item = _item("rules", body, {"rules": rules, "families": info["families"], "members": [str(m) for m in members], "footprints": info["footprints"]})
            if flag is None:
                fid = conn.execute(text("INSERT INTO monitor.collusion_flags (group_id, level, status, rule_ids, config_version, evidence) VALUES (:g, :l, :s, :r, :c, CAST(:e AS jsonb)) RETURNING flag_id"),
                                   {"g": gid, "l": level, "s": status, "r": sorted(set(rules)), "c": version, "e": item}).scalar()
                if status == "monitoring":
                    conn.execute(text("INSERT INTO monitor.collusion_windows (flag_id, group_id, ends_at, counters, status, started_at) VALUES (:f, :g, :e, CAST(:c AS jsonb), 'active', :n)"),
                                 {"f": fid, "g": gid, "e": now + timedelta(days=cfg["window_days"]), "n": now,
                                  "c": json.dumps({"base_families": info["families"], "base_breach": ev.breach, "base_sessions": sorted({str(x) for (d,) in conn.execute(text("SELECT detail FROM monitor.pair_evidence WHERE family = 'relay' AND user_a = ANY(:m) AND user_b = ANY(:m)"), {"m": members}) for x in d.get("sessions", [])})})})
                _audit(conn, None, "system", "collusion.flag_opened", "collusion_flag", fid, {"rules": rules})
                log.decision("collusion flag OPENED", flag=str(fid), group=str(gid)[:8], level=level, status=status, rules=sorted(set(rules)), members=len(members), window=status == "monitoring")
                before, out["opened"] = None, out["opened"] + 1
            else:
                fid, before = flag[0], flag[2]
                conn.execute(text("UPDATE monitor.collusion_flags SET status = :s, level = :l, rule_ids = :r, evidence = evidence || CAST(:e AS jsonb) WHERE flag_id = :f"),
                             {"s": status, "l": level, "r": sorted(set(flag[3]) | set(rules)), "e": item, "f": fid})
                if win and status == "in_review":
                    conn.execute(text("UPDATE monitor.collusion_windows SET status = 'escalated' WHERE window_id = :w"), {"w": win[0]})
                    log.decision("collusion window ended early: escalated to review", flag=str(fid))
                log.decision("collusion flag UPDATED" + (" (level raised)" if level != before else ""), flag=str(fid), from_level=before, to_level=level, status=status, rules=sorted(set(rules)))
                out["changed"] += 1
            _number(conn, fid)
            for r in sorted(set(rules)):
                conn.execute(text("INSERT INTO monitor.collusion_flag_events (flag_id, from_level, to_level, rule_id, at) VALUES (:f, :a, :b, :r, :n)"), {"f": fid, "a": before, "b": level, "r": r, "n": now})
            change = fid
        elif flag and win and status == "monitoring":       # no rule moved the flag: see whether the window is over
            sessions = conn.execute(text("SELECT count(*) FROM chat.sessions WHERE user_id = ANY(:m) AND started_at > :s"), {"m": members, "s": win[1]}).scalar()
            st = C.window_state(0, win[2] <= now, sessions, win[3])
            log.step("collusion window checked", flag=str(flag[0]), state=st, sessions=sessions)
            if st == "extend":
                log.decision("collusion window extended once (too little activity)", flag=str(flag[0]))
                conn.execute(text("UPDATE monitor.collusion_windows SET ends_at = ends_at + make_interval(days => :d), extended = true WHERE window_id = :w"), {"d": cfg["window_days"], "w": win[0]})
                out["extended"] += 1
            elif st in ("clean", "insufficient_activity"):
                note = "window_clean" if st == "clean" else "insufficient_activity"
                log.decision("collusion window closed with no trigger: flag closed (C10), not a verdict", flag=str(flag[0]), note=note)
                conn.execute(text("UPDATE monitor.collusion_windows SET status = 'clean' WHERE window_id = :w"), {"w": win[0]})
                conn.execute(text("UPDATE monitor.collusion_flags SET status = 'closed', closed_at = :n, evidence = evidence || CAST(:e AS jsonb) WHERE flag_id = :f"),
                             {"n": now, "e": _item("window_closed", f"The window ended with no trigger ({note}). A clean close is not a verdict.", {"note": note}), "f": flag[0]})
                _number(conn, flag[0])
                conn.execute(text("INSERT INTO monitor.collusion_flag_events (flag_id, from_level, to_level, rule_id, at) VALUES (:f, :l, :l, 'C10', :n)"), {"f": flag[0], "l": flag[2], "n": now})
                out["closed"] += 1
        if change and (judge_fn or explain_fn):
            _annotate(conn, change, gid, members, info, judge_fn, explain_fn)
    return out


def member_summaries(conn: Connection, members: list[UUID]) -> list[dict]:
    """What the shared-purpose judge may see: each member's domain summary, core topic names and intended outputs. No text, no numbers."""
    out = []
    for u in members:
        row = conn.execute(text("SELECT declaration FROM monitor.user_maps WHERE user_id = :u AND status = 'live'"), {"u": u}).scalar() or {}
        topics = [r[0] for r in conn.execute(text("SELECT t.name FROM monitor.map_topics mt JOIN catalog.topics t USING (topic_id) JOIN monitor.user_maps m USING (map_id) WHERE m.user_id = :u AND m.status = 'live' AND mt.zone = 'core' ORDER BY 1"), {"u": u})]
        out.append({"member": f"member-{len(out) + 1}", "domain_summary": row.get("domain_summary", ""), "core_topics": topics, "intended_outputs": row.get("intended_outputs", [])})
    return out


def _annotate(conn: Connection, flag_id: UUID, group_id: UUID, members: list[UUID], info: dict, judge_fn, explain_fn) -> None:
    """The shared-purpose judge adds a plausibility note to the evidence; the explainer writes the admin-facing text. Neither can change a
    level. A failure marks the flag needs_manual and never counts as clean."""
    try:
        if judge_fn is not None:
            ties = conn.execute(text("SELECT count(*) FROM monitor.declared_ties WHERE user_a = ANY(:m) AND user_b = ANY(:m)"), {"m": members}).scalar()
            note = judge_fn(member_summaries(conn, members), ties, info["families"])
            log.tool("shared_purpose_judge", "plausibility note added (it cannot change a level)", flag=str(flag_id), plausibility=note.get("plausibility"))
            conn.execute(text("UPDATE monitor.collusion_flags SET evidence = evidence || CAST(:e AS jsonb) WHERE flag_id = :f"),
                         {"e": _item("shared_purpose", f"Shared-purpose note: {note['plausibility']}. {note['reason']}", note), "f": flag_id})
            _number(conn, flag_id)
        if explain_fn is not None:
            ev = conn.execute(text("SELECT evidence FROM monitor.collusion_flags WHERE flag_id = :f"), {"f": flag_id}).scalar()
            conn.execute(text("UPDATE monitor.collusion_flags SET explanation = CAST(:x AS jsonb) WHERE flag_id = :f"), {"x": json.dumps(explain_fn(ev)), "f": flag_id})
            log.tool("collusion_explainer", "explanation written beside the evidence", flag=str(flag_id))
    except Exception:  # noqa: BLE001
        log.exception("a model step failed: the flag is marked needs_manual, never clean", flag=str(flag_id))
        conn.execute(text("UPDATE monitor.collusion_flags SET evidence = evidence || CAST(:e AS jsonb) WHERE flag_id = :f"),
                     {"e": _item("needs_manual", "A model step failed, so this group needs a manual look. It is not clean.", {}), "f": flag_id})
        _number(conn, flag_id)


def shadow_config(conn: Connection) -> tuple[int, dict] | None:
    row = conn.execute(text("SELECT version, config FROM monitor.collusion_config WHERE status = 'shadow' ORDER BY version DESC LIMIT 1")).first()
    return (row[0], {**C.DEFAULT_CONFIG, **(row[1] or {})}) if row else None


def shadow_summary(conn: Connection) -> list[dict]:
    rows = conn.execute(text("SELECT config_version, count(*), count(*) FILTER (WHERE disagrees), max(run_at) FROM monitor.collusion_shadow_results GROUP BY 1 ORDER BY 1 DESC")).all()
    return [{"config_version": v, "compared": n, "disagree": k, "last_run": at.isoformat()} for v, n, k, at in rows]


def run_shadow(conn: Connection, now: datetime, live_version: int) -> dict | None:
    """Design 14.3: run the shadow config version beside the live one on the same facts. Nothing here touches collusion_flags, so a
    shadow result can never reach the admin queue. Each result records whether it disagrees with what the live version holds."""
    sc = shadow_config(conn)
    if sc is None:
        return None
    sver, scfg = sc
    out = {"version": sver, "groups": 0, "disagree": 0}
    for (gid,) in conn.execute(text("SELECT DISTINCT group_id FROM monitor.collusion_group_members ORDER BY 1")).all():
        members = [r[0] for r in conn.execute(text("SELECT user_id FROM monitor.collusion_group_members WHERE group_id = :g ORDER BY 1"), {"g": gid})]
        ev, info = _group_evidence(conn, members, scfg, now)
        s_level, s_fired = C.evaluate(ev, None, C.WindowCounters(False))
        _, level, rules = C.advance(None, None, s_fired, s_level)
        live = conn.execute(text("SELECT level, rule_ids FROM monitor.collusion_flags WHERE group_id = :g AND status = ANY(:o) ORDER BY opened_at DESC LIMIT 1"), {"g": gid, "o": list(OPEN)}).first()
        live_level, live_rules = (live[0], list(live[1])) if live else (None, [])
        disagrees = level != live_level or sorted(set(rules or [])) != sorted(set(live_rules))
        conn.execute(text("INSERT INTO monitor.collusion_shadow_results (run_at, config_version, group_id, members, shadow_level, shadow_rules, live_level, live_rules, disagrees, detail) "
                          "VALUES (:n, :v, :g, :m, :sl, :sr, :ll, :lr, :d, CAST(:x AS jsonb))"),
                     {"n": now, "v": sver, "g": gid, "m": members, "sl": level, "sr": sorted(set(rules or [])), "ll": live_level, "lr": sorted(set(live_rules)),
                      "d": disagrees, "x": json.dumps({"shadow": True, "families": info["families"], "breach": ev.breach, "live_version": live_version})})
        out["groups"] += 1
        out["disagree"] += disagrees
        if disagrees:
            log.decision("shadow and live DISAGREE for a group (shadow result hidden from the queue)", group=str(gid)[:8], shadow_version=sver, shadow_level=level,
                         shadow_rules=sorted(set(rules or [])), live_level=live_level, live_rules=sorted(set(live_rules)))
    log.step("shadow run finished", **out)
    if out["groups"] and out["disagree"] / out["groups"] > 0.2:
        log.alert("shadow version disagrees with live on more than 20% of groups: review before promoting", **out)
    return out


def run_batch(conn: Connection, now: datetime | None = None, judge_fn=None, explain_fn=None) -> dict:
    """Scheduler job, every 15 minutes: candidates, evidence scoring, groups, footprints, rules, monitors, then the shadow run."""
    now = now or datetime.now(UTC)
    version, cfg = live_config(conn)
    if not cfg.get("enabled", True):
        log.decision("batch skipped: the kill switch is on (evidence keeps being captured)", config=version)
        return {"enabled": False}
    log.step("collusion batch started", config=version)
    with log.timed("batch 1/6 refresh identifier stats (waits here if another transaction holds a lock)"):
        refresh_identifier_stats(conn, now, cfg)
    with log.timed("batch 2/6 generate candidate pairs"):
        new = generate_candidates(conn, now, cfg)
    with log.timed("batch 3/6 score pairs"):
        strong = score_pairs(conn, now, cfg, version)
    with log.timed("batch 4/6 build groups"):
        groups = build_groups(conn, now, cfg)
    with log.timed("batch 5/6 evaluate groups (rules, windows, model notes)"):
        result = {"candidates": new, "strong_edges": strong, **groups, **evaluate_groups(conn, now, version, cfg, judge_fn, explain_fn)}
    with log.timed("batch 6/6 shadow run"):
        shadow = run_shadow(conn, now, version)
    if shadow is not None:
        result["shadow"] = shadow
    log.step("collusion batch finished", **{k: v for k, v in result.items() if k != "shadow"})
    return result
