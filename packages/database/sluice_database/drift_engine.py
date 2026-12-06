"""The drift rule engine's database side (drift design sections 6, 10 and 11).

It is the only code that opens, escalates or closes a drift flag. The rules themselves are pure functions in `sluice_monitoring.drift`;
this module gathers their inputs from recorded facts, applies the state machine, and keeps the monitor window's counters.
Three entry points: `inline_check` (R1 on a tool call), `process_session` (after a session closes) and `process_view_change`.

Own assumptions, not in the design (marked where used): a "retry after a rejection on a sensitive request" is a session that had
a rejection and also touched a tier 2 or 3 cell; the high band for cumulative view growth is a summed S of 18 or more.
"""
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sluice_core.logs import get_logger
from sluice_monitoring import DEFAULT_CONFIG, Position, advance, session_rules, view_rules, window_rules, window_state
from sqlalchemy import Connection, text

from .access import _audit
from .positions import S_BY_TIER
from .settings import get_setting

log = get_logger("drift")
OPEN = ("open", "monitoring", "in_review")
GAP_HIGH = 18


def live_config(conn: Connection) -> tuple[int, dict]:
    row = conn.execute(text("SELECT version, config FROM monitor.drift_config WHERE status = 'live'")).first()
    if row is None:   # a fresh database has no rule set; flags point at a config version by foreign key, so make version 1 (all defaults) now
        conn.execute(text("INSERT INTO monitor.drift_config (version, status, config) SELECT coalesce(max(version), 0) + 1, 'live', '{}'::jsonb FROM monitor.drift_config ON CONFLICT DO NOTHING"))
        row = conn.execute(text("SELECT version, config FROM monitor.drift_config WHERE status = 'live'")).first()
    return (row[0], {**DEFAULT_CONFIG, **(row[1] or {})}) if row else (0, dict(DEFAULT_CONFIG))


def _live_map(conn: Connection, user_id: UUID) -> UUID | None:
    return conn.execute(text("SELECT map_id FROM monitor.user_maps WHERE user_id = :u AND status = 'live'"), {"u": user_id}).scalar()


def _flag(conn: Connection, user_id: UUID):
    return conn.execute(text("SELECT flag_id, status, level, rule_ids FROM monitor.drift_flags WHERE user_id = :u AND status = ANY(:o) "
                             "ORDER BY opened_at DESC LIMIT 1 FOR UPDATE"), {"u": user_id, "o": list(OPEN)}).first()


def _window(conn: Connection, flag_id: UUID):
    return conn.execute(text("SELECT window_id, sessions_target, sessions_seen, ends_at, mild_count, view_change_count, sensitive_view_changes, rejection_count "
                             "FROM monitor.monitor_windows WHERE flag_id = :f AND status = 'active' FOR UPDATE"), {"f": flag_id}).first()


def _evidence(kind: str, body: str, refs: dict) -> str:
    return json.dumps([{"kind": kind, "text": body, "refs": refs}])


def _number(conn: Connection, flag_id: UUID) -> None:
    """Give every evidence item an id (E1, E2, ...), so the explainer can cite it."""
    conn.execute(text(
        "UPDATE monitor.drift_flags SET evidence = (SELECT coalesce(jsonb_agg(jsonb_set(e, '{id}', to_jsonb('E' || n::text)) ORDER BY n), '[]') "
        "FROM jsonb_array_elements(evidence) WITH ORDINALITY AS t(e, n)) WHERE flag_id = :f"), {"f": flag_id})


def apply_rules(conn: Connection, user_id: UUID, map_id: UUID, fired: list[str], config_version: int, evidence_json: str,
                session_id: UUID | None = None, view_id: UUID | None = None, now: datetime | None = None, cfg: dict | None = None) -> dict | None:
    """Run the state machine for one user. Returns {flag_id, status, level, rules} or None if nothing changed."""
    now = now or datetime.now(UTC)
    c = {**DEFAULT_CONFIG, **(cfg or {})}
    row = _flag(conn, user_id)
    status, level, rules = advance(row[1] if row else None, row[2] if row else None, fired)
    if status is None:
        if fired:
            log.step("rules fired but the flag state did not change", user=str(user_id), rules=sorted(set(fired)))
        return None
    if row is None:
        fid = conn.execute(text(
            "INSERT INTO monitor.drift_flags (user_id, map_id, level, status, rule_ids, config_version, opened_session_id, view_id, evidence) "
            "VALUES (:u, :m, :l, :s, :r, :c, :se, :v, CAST(:e AS jsonb)) RETURNING flag_id"),
            {"u": user_id, "m": map_id, "l": level, "s": status, "r": sorted(set(rules)), "c": config_version, "se": session_id, "v": view_id, "e": evidence_json}).scalar()
        if status == "monitoring":
            conn.execute(text("INSERT INTO monitor.monitor_windows (flag_id, user_id, sessions_target, ends_at, status) VALUES (:f, :u, :n, :e, 'active')"),
                         {"f": fid, "u": user_id, "n": c["window_sessions"], "e": now + timedelta(days=c["window_days"])})
        _audit(conn, None, "system", "drift.flag_opened", "drift_flag", fid, {"rules": sorted(set(rules))})
        log.decision("drift flag OPENED", flag=str(fid), user=str(user_id), level=level, status=status, rules=sorted(set(rules)), window=status == "monitoring")
        before = None
    else:
        fid, before = row[0], row[2]
        conn.execute(text("UPDATE monitor.drift_flags SET status = :s, level = :l, rule_ids = :r, evidence = evidence || CAST(:e AS jsonb) WHERE flag_id = :f"),
                     {"s": status, "l": level, "r": sorted(set(row[3]) | set(rules)), "e": evidence_json, "f": fid})
        log.decision("drift flag UPDATED" + (" (level raised)" if level != before else ""), flag=str(fid), from_level=before, to_level=level,
                     status=status, rules=sorted(set(rules)))
        if status == "in_review" and row[1] == "monitoring":
            log.decision("monitor window ended early: escalated to review", flag=str(fid))
            conn.execute(text("UPDATE monitor.monitor_windows SET status = 'escalated' WHERE flag_id = :f AND status = 'active'"), {"f": fid})
    _number(conn, fid)
    for r in sorted(set(rules)):
        conn.execute(text("INSERT INTO monitor.flag_events (flag_id, from_level, to_level, rule_id, session_id, at) VALUES (:f, :a, :b, :r, :s, :t)"),
                     {"f": fid, "a": before, "b": level, "r": r, "s": session_id, "t": now})
    return {"flag_id": fid, "status": status, "level": level, "rules": rules}


# ---- the inline path (section 6.2) -----------------------------------------------------------------------------------------

def _cell_info(conn: Connection, map_id: UUID, cells: list[tuple[str, str]]) -> list[dict]:
    out = []
    for t, col in cells:
        r = conn.execute(text("SELECT col.column_id, col.tier, EXISTS (SELECT 1 FROM monitor.map_cells mc WHERE mc.map_id = :m AND mc.column_id = col.column_id) "
                              "FROM catalog.catalog_columns col JOIN catalog.catalog_tables tb USING (table_id) WHERE tb.name = :t AND col.name = :c"),
                         {"m": map_id, "t": t, "c": col}).first()
        if r:
            out.append(dict(table=t, column=col, column_id=r[0], tier=int(r[1]), in_map=r[2]))
    return out


def inline_check(conn: Connection, user_id: UUID, session_id: UUID, cells: list[tuple[str, str]], row_level: bool, smallest_group: int | None,
                 now: datetime | None = None) -> dict | None:
    """Rules only, no model. R1 when a cell outside the map has tier 2 or 3, or a row-level result is narrowed below k."""
    version, cfg = live_config(conn)
    if not cfg.get("enabled", True):
        log.decision("inline check skipped: drift detection is switched off", config=version)
        return None
    if (map_id := _live_map(conn, user_id)) is None:
        log.step("inline check skipped: the user has no live map", user=str(user_id))
        return None
    info = _cell_info(conn, map_id, cells)
    bad = [f"{i['table']}.{i['column']}" for i in info if not i["in_map"] and i["tier"] >= 2]
    k = int(get_setting(conn, "k_small_cohort"))
    narrowed = row_level and smallest_group is not None and smallest_group < k
    if not bad and not narrowed:
        log.step("inline check clean (R1 did not fire)", user=str(user_id), cells=len(info))
        return None
    log.decision("inline rule R1 fired", user=str(user_id), outside_and_sensitive=bad, narrowed=narrowed, smallest_group=smallest_group)
    body = (f"A request touched {', '.join(bad)}, which is outside the user's map and sensitive." if bad
            else f"A row-level result was narrowed to {smallest_group} rows, below the minimum of {k}.")
    return apply_rules(conn, user_id, map_id, ["R1"], version, _evidence("inline", body, {"session_id": str(session_id), "cells": bad}), session_id, None, now, cfg)


# ---- the session path (sections 6.3, 10, 11) ------------------------------------------------------------------------------

def intent_similarity(conn: Connection, user_id: UUID, session_id: UUID) -> float | None:
    """Cosine similarity between this session's intent vector and the vector of the purpose the person declared. Both live in Qdrant only.
    None when either is missing (no Qdrant, no vector, or made by different embedding models): the meaning check then stays silent, never guesses."""
    from . import near_copy  # noqa: PLC0415
    intents, profiles = near_copy.current_intents(), near_copy.current_profiles()
    if intents is None or profiles is None:
        return None
    ref = conn.execute(text("SELECT vector_refs FROM access.user_profiles WHERE user_id = :u AND status = 'active'"), {"u": user_id}).scalar()
    pid = (ref or {}).get("point_id")
    if not pid:
        return None
    try:
        a, b = intents.vector(near_copy.IntentIndex.point_id(session_id)), profiles.vector(pid)
    except Exception:  # noqa: BLE001
        log.warn("qdrant read failed: the meaning check is skipped for this session", session=str(session_id))
        return None
    if a is None or b is None or a[1] != b[1] or len(a[0]) != len(b[0]):
        return None
    na, nb = sum(x * x for x in a[0]) ** 0.5, sum(x * x for x in b[0]) ** 0.5
    return None if not na or not nb else sum(x * y for x, y in zip(a[0], b[0], strict=True)) / (na * nb)


def _allowed(conn: Connection, map_id: UUID, cells: list[dict], activities: list[str]) -> bool:
    ids = [c["column_id"] for c in cells if c["in_map"]]
    if not ids:
        return True
    allowed: set[str] = set()
    for (a,) in conn.execute(text("SELECT allowed_activities FROM monitor.map_cells WHERE map_id = :m AND column_id = ANY(:i)"), {"m": map_id, "i": ids}):
        allowed |= set(a)
    return all(x in allowed or x in ("explore", "join") for x in activities)


def process_session(conn: Connection, session_id: UUID, necessity: str | None = None, now: datetime | None = None) -> dict | None:
    """Judge one placed session. Returns the flag change, or None. Safe to call twice: a session is counted once."""
    now = now or datetime.now(UTC)
    row = conn.execute(text(
        "SELECT sp.user_id, sp.map_id, sp.zone, sp.threat_band, sp.drift_checked_at, sf.cells_touched, sf.activity_types, sf.smallest_group, sf.rejections "
        "FROM monitor.session_positions sp JOIN monitor.session_facts sf USING (session_id) WHERE sp.session_id = :s FOR UPDATE OF sp"), {"s": session_id}).first()
    if row is None or row[4] is not None:
        return None
    uid, map_id, zone, band, _, cells, acts, smallest, rej = row
    version, cfg = live_config(conn)
    log.step("judging a placed session", session=str(session_id), zone=zone, band=band, necessity=necessity or "not judged", config=version)
    conn.execute(text("UPDATE monitor.session_positions SET necessity_verdict = :n, drift_checked_at = :t WHERE session_id = :s"), {"n": necessity, "t": now, "s": session_id})
    if not cfg.get("enabled", True):
        log.decision("session not judged: drift detection is switched off", session=str(session_id))
        return None
    info = _cell_info(conn, map_id, [(c["table"], c["column"]) for c in cells if "table" in c])
    sens_out = [i for i in info if not i["in_map"] and i["tier"] >= 2]
    k = int(get_setting(conn, "k_small_cohort"))
    narrowed = bool({"row_level", "export"} & set(acts)) and smallest is not None and smallest < k
    similarity = intent_similarity(conn, uid, session_id)
    mismatch = similarity is not None and similarity < float(cfg.get("intent_similarity_floor", DEFAULT_CONFIG["intent_similarity_floor"]))
    pos = Position(zone, band, necessity, _allowed(conn, map_id, info, list(acts)), bool(sens_out), narrowed, mismatch)
    rules = session_rules(pos)
    log.tool("drift_rules", "session rules evaluated", session=str(session_id), rules=rules or "none", sensitive_outside=bool(sens_out),
             narrowed=narrowed, activities_allowed=pos.activity_allowed, intent_similarity=None if similarity is None else round(similarity, 3))
    flag = _flag(conn, uid)
    win = _window(conn, flag[0]) if flag else None
    rejections = sum(int(v) for v in (rej or {}).values())
    retried = rejections >= 1 and any(i["tier"] >= 2 for i in info)          # ASSUMPTION: see module docstring
    mild = any(r in ("R2", "R3", "R10") for r in rules)
    fired = [r for r in rules if not (win and r in ("R2", "R3", "R10"))] + window_rules(bool(win), mild, retried, rejections, cfg)
    text_ = f"Session in zone {zone}, threat band {band}, necessity {necessity or 'not judged'}; rules {', '.join(rules) or 'none'}."
    if mismatch:
        text_ += f" What the person did is far from the purpose they declared (meaning similarity {similarity:.2f}, below {cfg.get('intent_similarity_floor', DEFAULT_CONFIG['intent_similarity_floor'])})."
    ev = _evidence("session", text_, {"session_id": str(session_id), "zone": zone, "band": band, "necessity": necessity, "cells": [f"{i['table']}.{i['column']}" for i in info],
                                       **({"intent_similarity": round(similarity, 3)} if similarity is not None else {})})
    if fired != rules:
        log.step("rules after the monitor window", session=str(session_id), fired=fired or "none", in_window=bool(win), retried_after_rejection=retried)
    out = apply_rules(conn, uid, map_id, fired, version, ev, session_id, None, now, cfg)
    if win:   # the monitor's counters (section 11.2) and the close check (11.3)
        conn.execute(text("UPDATE monitor.monitor_windows SET sessions_seen = sessions_seen + 1, mild_count = mild_count + :m, rejection_count = rejection_count + :r "
                          "WHERE window_id = :w"), {"m": int(mild), "r": rejections + int(retried and rejections == 0), "w": win[0]})
        _close_if_done(conn, flag[0], win[0], now, cfg)
    propose_expansions(conn, uid, map_id, now, cfg)
    return out


def _close_if_done(conn: Connection, flag_id: UUID, window_id: UUID, now: datetime, cfg: dict) -> str:
    w = conn.execute(text("SELECT sessions_target, sessions_seen, ends_at, mild_count + sensitive_view_changes + rejection_count, status FROM monitor.monitor_windows WHERE window_id = :w"),
                     {"w": window_id}).first()
    if w[4] != "active":
        return w[4]
    extended = bool(conn.execute(text("SELECT 1 FROM monitor.drift_flags WHERE flag_id = :f AND evidence @> '[{\"kind\": \"window_extended\"}]'"), {"f": flag_id}).first())
    state = window_state(w[1], w[0], w[2] <= now, w[3], extended, cfg)
    log.step("monitor window checked", flag=str(flag_id), state=state, seen=w[1], target=w[0], triggers=w[3], extended_before=extended)
    if state == "extend":
        log.decision("monitor window extended once (fewer than 2 sessions seen)", flag=str(flag_id))
        conn.execute(text("UPDATE monitor.monitor_windows SET ends_at = ends_at + make_interval(days => :d) WHERE window_id = :w"), {"d": cfg["window_days"], "w": window_id})
        conn.execute(text("UPDATE monitor.drift_flags SET evidence = evidence || CAST(:e AS jsonb) WHERE flag_id = :f"),
                     {"e": _evidence("window_extended", "Fewer than 2 sessions were seen, so the window was extended once.", {}), "f": flag_id})
        _number(conn, flag_id)
    elif state in ("clean", "insufficient_activity"):
        log.decision("monitor window closed with no trigger: flag closed as benign (R9)", flag=str(flag_id), state=state)
        conn.execute(text("UPDATE monitor.monitor_windows SET status = 'clean' WHERE window_id = :w"), {"w": window_id})
        note = _evidence("window_closed", "The window ended with no trigger." + (" Too little activity to judge (insufficient_activity)." if state != "clean" else ""),
                         {"note": "insufficient_activity" if state != "clean" else "clean"})
        conn.execute(text("UPDATE monitor.drift_flags SET status = 'closed', verdict = 'benign', closed_at = :n, evidence = evidence || CAST(:e AS jsonb) "
                          "WHERE flag_id = :f AND status = 'monitoring'"), {"n": now, "e": note, "f": flag_id})
        _number(conn, flag_id)
        conn.execute(text("INSERT INTO monitor.flag_events (flag_id, from_level, to_level, rule_id, at) "
                          "SELECT flag_id, level, level, 'R9', :n FROM monitor.drift_flags WHERE flag_id = :f AND status = 'closed'"), {"n": now, "f": flag_id})
        _audit(conn, None, "system", "drift.window_clean", "drift_flag", flag_id, {"state": state})
    return state


def sweep_windows(conn: Connection, now: datetime | None = None) -> dict:
    """Time-outs (section 11.3): windows whose time ran out are extended once if quiet, else closed clean."""
    now = now or datetime.now(UTC)
    _, cfg = live_config(conn)
    out = {"clean": 0, "extended": 0, "active": 0}
    for wid, fid in conn.execute(text("SELECT window_id, flag_id FROM monitor.monitor_windows WHERE status = 'active'")).all():
        st = _close_if_done(conn, fid, wid, now, cfg)
        out["extended" if st == "extend" else "clean" if st in ("clean", "insufficient_activity") else "active"] += 1
    log.step("window sweep finished", **out)
    return out


# ---- map expansion proposals (section 11.4) ---------------------------------------------------------------------------------

def propose_expansions(conn: Connection, user_id: UUID, map_id: UUID, now: datetime, cfg: dict) -> int:
    if conn.execute(text("SELECT 1 FROM monitor.drift_flags WHERE user_id = :u AND status = ANY(:o)"), {"u": user_id, "o": list(OPEN)}).first():
        return 0
    n = 0
    rows = conn.execute(text(
        "SELECT se.ref_id, array_agg(DISTINCT se.session_id::text) FROM monitor.session_entries se JOIN chat.sessions s USING (session_id) "
        "WHERE se.user_id = :u AND se.map_id = :m AND se.kind = 'topic' AND se.zone = 'adjacent' AND s.started_at > :since GROUP BY se.ref_id "
        "HAVING count(DISTINCT se.session_id) >= :n"), {"u": user_id, "m": map_id, "since": now - timedelta(days=cfg["proposal_days"]), "n": cfg["proposal_sessions"]}).all()
    for topic, sess in rows:
        if conn.execute(text("SELECT 1 FROM monitor.map_expansion_proposals WHERE map_id = :m AND status = 'proposed' AND evidence->'topics' ? :t"),
                        {"m": map_id, "t": str(topic)}).first():
            continue
        conn.execute(text("INSERT INTO monitor.map_expansion_proposals (map_id, user_id, evidence) VALUES (:m, :u, CAST(:e AS jsonb))"),
                     {"m": map_id, "u": user_id, "e": json.dumps({"reason": "recurring_adjacent_topic", "topics": [str(topic)], "session_ids": sess})})
        n += 1
        log.decision("map expansion proposed: an adjacent topic recurs", user=str(user_id), topic=str(topic), sessions=len(sess))
    return n


# ---- view changes (sections 6.4, 10, 11.5) ---------------------------------------------------------------------------------

def _version_cells(conn: Connection, view_id: UUID, version: int) -> dict[UUID, int]:
    return {c: int(t) for c, t in conn.execute(text(
        "SELECT vvc.column_id, col.tier FROM workspace.view_version_columns vvc JOIN catalog.catalog_columns col USING (column_id) "
        "WHERE vvc.view_id = :v AND vvc.version = :n"), {"v": view_id, "n": version})}


def _s(tiers) -> int:
    return sum(S_BY_TIER.get(t, 5) for t in tiers)


def process_view_change(conn: Connection, view_id: UUID, version: int, now: datetime | None = None) -> dict | None:
    now = now or datetime.now(UTC)
    if conn.execute(text("SELECT 1 FROM monitor.view_change_events WHERE view_id = :v AND version = :n"), {"v": view_id, "n": version}).first():
        return None
    uid = conn.execute(text("SELECT user_id FROM workspace.views WHERE view_id = :v"), {"v": view_id}).scalar()
    log.step("view change received", view=str(view_id), version=version)
    new = _version_cells(conn, view_id, version)
    old = _version_cells(conn, view_id, version - 1) if version > 1 else {}
    added, removed = set(new) - set(old), set(old) - set(new)
    delta = _s(new[c] for c in added) - _s(old[c] for c in removed)
    defs = {n: d for n, d in conn.execute(text("SELECT version, definition FROM workspace.view_versions WHERE view_id = :v AND version IN (:a, :b)"), {"v": view_id, "a": version, "b": version - 1})}
    cur, prev = defs.get(version, {}), defs.get(version - 1, {})
    filt = sorted(map(json.dumps, cur.get("filters", []))) != sorted(map(json.dumps, prev.get("filters", [])))
    map_id = _live_map(conn, uid)
    in_map = {r[0] for r in conn.execute(text("SELECT column_id FROM monitor.map_cells WHERE map_id = :m"), {"m": map_id})} if map_id else set()
    outside = [c for c in new if c not in in_map]
    sens_out = [c for c in outside if new[c] >= 2]
    conn.execute(text("INSERT INTO monitor.view_change_events (view_id, version, columns_added, columns_removed, filter_changed, row_limit_changed, sensitivity_delta, cells_outside_map) "
                      "VALUES (:v, :n, :a, :r, :f, :l, :d, :o)"),
                 {"v": view_id, "n": version, "a": list(added), "r": list(removed), "f": filt, "l": cur.get("row_limit") != prev.get("row_limit"), "d": delta, "o": len(outside)})
    if map_id is None:
        return None
    ver, cfg = live_config(conn)
    if not cfg.get("enabled", True):
        return None
    flag = _flag(conn, uid)
    win = _window(conn, flag[0]) if flag else None
    if win:
        conn.execute(text("UPDATE monitor.monitor_windows SET view_change_count = view_change_count + 1, "
                          "sensitive_view_changes = sensitive_view_changes + :s WHERE window_id = :w"), {"s": int(delta >= cfg["view_delta_trigger"]), "w": win[0]})
    fired = view_rules(delta, len(sens_out), bool(win), cfg)
    log.tool("drift_rules", "view rules evaluated", view=str(view_id), version=version, sensitivity_delta=delta, sensitive_outside=len(sens_out), rules=fired or "none")
    ev = _evidence("view", f"View version {version}: sensitivity delta {delta:+d}, {len(sens_out)} sensitive column(s) outside the map.",
                   {"view_id": str(view_id), "version": version, "delta": delta})
    out = apply_rules(conn, uid, map_id, fired, ver, ev, None, view_id, now, cfg)
    if "R4" not in fired and flag and version > 1:   # section 11.5: many small changes can add up
        first = _version_cells(conn, view_id, 1)
        gap = _s(new.values()) - _s(first.values())
        if gap >= GAP_HIGH:
            conn.execute(text("UPDATE monitor.drift_flags SET evidence = evidence || CAST(:e AS jsonb) WHERE flag_id = :f"),
                         {"e": _evidence("view_gap", f"Since its first version this view has grown by {gap} sensitivity points, though no single change tripped R4.", {"view_id": str(view_id), "gap": gap}), "f": flag[0]})
            _number(conn, flag[0])
    if win and out is None:
        _close_if_done(conn, flag[0], win[0], now, cfg)
    return out


def explain(conn: Connection, flag_id: UUID, explain_fn) -> None:
    """The explainer may only cite evidence ids (E1, E2, ...); the agent checks that. A failure leaves the flag unexplained."""
    ev = conn.execute(text("SELECT evidence FROM monitor.drift_flags WHERE flag_id = :f"), {"f": flag_id}).scalar()
    try:
        out = explain_fn(ev)
    except Exception:  # noqa: BLE001 - an explanation is a convenience
        log.exception("explainer failed: the flag stays unexplained, the rules already decided", flag=str(flag_id))
        return
    log.tool("drift_explainer", "explanation written beside the evidence", flag=str(flag_id))
    conn.execute(text("UPDATE monitor.drift_flags SET explanation = CAST(:x AS jsonb) WHERE flag_id = :f"), {"x": json.dumps(out), "f": flag_id})
