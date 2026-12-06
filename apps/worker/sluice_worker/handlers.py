"""One handler per topic. Each runs inside the caller's transaction, so a failure leaves the event unclaimed for a retry."""
from collections.abc import Callable
from uuid import UUID

from sluice_core.logs import get_logger
from sluice_database import catalog, collusion_capture, drift_engine, facts, maps, monitor, positions, reports, sessions
from sluice_risk_scoring import DEFAULT_WEIGHTS, build_report, rule_checks
from sluice_risk_scoring.scoring import BAND_CUTS

from .actionstore import ActionStore

log = get_logger("worker")


def _text_assessment(conn, rid: UUID, text_fn):
    """Run the text agent if there is one. Any failure leaves the three checks as not_checked: the report is still made, never held back."""
    if text_fn is None:
        log.decision("text checks skipped: no model is configured (SLUICE_LLM_GATEWAY_URL / KEY)", request=str(rid))
        return None, "no model is configured for the text agent"
    inputs = reports.request_text_inputs(conn, rid)
    if inputs is None or not any((v or "").strip() for v in inputs["answers"].values()):
        log.decision("text checks skipped: the request has no written answers", request=str(rid))
        return None, "the applicant gave no written answers"
    try:
        with log.timed("profiler: text agent", request=str(rid), datasets=len(inputs["datasets"])):
            a = text_fn(inputs["answers"], inputs["datasets"])
    except Exception as e:  # noqa: BLE001 - a model failure must not stop the report
        log.warn("text agent failed; its checks stay not_checked", request=str(rid), error=type(e).__name__, reason=str(e)[:120])
        return None, "the text agent could not be run: " + type(e).__name__
    log.tool("text_agent", "assessment received", request=str(rid), interest_to_intent=a.interest_to_intent.score,
             consistency=a.text_consistency.score, specificity=a.text_specificity.score)
    return a, ""


def handle_request_submitted(conn, payload: dict, text_fn: Callable[[dict, list[dict]], object] | None = None) -> None:
    rid = UUID(payload["request_id"])
    log.step("building the risk report", request=str(rid), agent_on=text_fn is not None)
    with log.timed("profiler: load request facts", request=str(rid)):
        facts = reports.request_facts(conn, rid)
    log.db("request facts loaded", request=str(rid), tables=len(facts["tiers"]), has_orcid=bool(facts.get("orcid")))
    assessment, why_not = _text_assessment(conn, rid, text_fn)
    checks = rule_checks(rid, facts, assessment, why_not or "needs the text agent, which did not run")
    with log.timed("profiler: load rubric and weights", request=str(rid)):
        rubric, ws = reports.ensure_defaults(conn, DEFAULT_WEIGHTS, list(BAND_CUTS))
    report = build_report(rid, "rules-v1", ws, checks)
    with log.timed("profiler: store report", request=str(rid)):
        reports.store_report(conn, rid, report, checks, rubric, ws)
    log.tool("profiler", "risk report stored", request=str(rid), checks=len(checks))


def handle_session_closed(conn, payload: dict, config_version: int = 1, intent_fn: Callable[[list[str], list[str]], object] | None = None,
                          embed_fn: Callable[[list[str]], tuple[list[list[float]], str]] | None = None,
                          necessity_fn: Callable[[dict, str, list[dict], bool], str] | None = None,
                          explain_fn: Callable[[list[dict]], dict] | None = None) -> dict | None:
    """A closed session becomes facts, then an intent (if a model is configured), then a place on the user's map, a necessity
    verdict (if a model is configured), the drift rules, and finally 'processed'. Returns the flag change, if any.

    `intent_fn(questions, topic_names)` returns a SessionIntent. `necessity_fn(declaration, intent_summary, cells, second_opinion)`
    returns necessary, partly or not_necessary; it never receives tiers, the threat score or the zone (design 12.3)."""
    sid = UUID(payload["session_id"])
    uid = UUID(payload["user_id"]) if payload.get("user_id") else None
    if uid is None:
        log.decision("session skipped: visitors are not monitored", session=str(sid))
        return None   # visitors are not monitored
    log.step("session closed: processing", session=str(sid), user=str(uid), intent_model=intent_fn is not None, necessity_model=necessity_fn is not None)
    facts.build_session_facts(conn, sid)
    log.step("session facts built", session=str(sid))
    summary = None
    if intent_fn is not None:
        questions = sessions.user_messages(conn, sid)
        if questions:
            i = intent_fn(questions, catalog.active_topic_names(conn))
            vec, model = (None, None)
            if embed_fn is not None:
                vectors, model = embed_fn([i.summary])
                vec = vectors[0]
            facts.write_session_intent(conn, sid, uid, i.summary, i.topics, i.specificity, vec, model)
            summary = i.summary
            log.tool("intent_agent", "session intent written", session=str(sid), topics=i.topics, specificity=i.specificity, embedded=vec is not None)
        else:
            log.decision("no intent: the session has no user questions", session=str(sid))
    placed = positions.resolve_session(conn, sid)     # trajectory: where the session sat on the user's live map
    if placed is None:
        log.decision("session not placed: the user has no live knowledge map (drift stays off)", session=str(sid))
    else:
        log.step("session placed on the map", session=str(sid), zone=placed["zone"], band=placed["band"])
    verdict = None
    if placed is not None and necessity_fn is not None and summary is not None:
        decl, cells = maps.judge_inputs(conn, sid)
        second = placed["zone"] == "adjacent" or placed["band"] != "low"
        verdict = necessity_fn(decl, summary, cells, second)
        log.tool("necessity_judge", "verdict", session=str(sid), verdict=verdict, second_opinion=second)
    change = drift_engine.process_session(conn, sid, verdict) if placed is not None else None
    if change and explain_fn is not None:
        explain_flag(conn, change["flag_id"], explain_fn)
    sessions.mark_processed(conn, sid)
    log.step("session processed", session=str(sid), flag_changed=change is not None)
    return change


def handle_enforcement(conn, payload: dict, store: ActionStore) -> bool:
    eid, uid = UUID(payload["enforcement_id"]), payload["user_id"]
    action = monitor.enforcement_action(conn, eid)
    ref = store.apply(str(eid), uid, action)
    log.decision("enforcement applied through the action store", enforcement=str(eid), action=action, user=uid, ref=ref)
    return monitor.mark_applied(conn, eid, ref)


__all__ = ["handle_request_submitted", "handle_session_closed", "handle_enforcement", "catalog"]


def handle_view_requested(conn, payload: dict, data_engine, max_rows_setting) -> None:
    """Build a saved view on the data plane. The definition is re-validated and re-filtered here, because the worker must not trust
    that the API did it. A failure marks the view failed instead of retrying forever."""
    from sluice_contracts.views import ViewDefinition  # noqa: PLC0415
    from sluice_database import access, views  # noqa: PLC0415
    from sluice_sql_firewall import Allowed, check_sql, create_view, view_names  # noqa: PLC0415
    from sluice_view_builder import ColumnMeta, build_sql, validate_definition  # noqa: PLC0415

    vid, ver, uid = UUID(payload["view_id"]), int(payload["version"]), UUID(payload["user_id"])
    d: ViewDefinition = views.get_definition(conn, vid, ver)
    log.step("building a saved view", view=str(vid), version=ver)
    if data_engine is None:
        log.error("cannot build the view: the worker has no data database. Set SLUICE_DATA_DATABASE_URL and restart the worker", view=str(vid))
    try:
        grants = set(access.active_grants(conn, uid))
        cols = {r["column_id"]: ColumnMeta(r["column_id"], r["table_id"], r["table_name"], r["name"], r["tier"])
                for r in catalog.column_meta(conn, list(d.tables))}
        max_rows = max_rows_setting(conn)
        validate_definition(d, cols, grants, max_rows)
        sql = build_sql(d, cols)
        allowed: dict[str, set[str]] = {}
        for c in d.columns:
            allowed.setdefault(cols[c.column_id].table_name, set()).add(cols[c.column_id].name)
        for f in d.filters:
            allowed.setdefault(cols[f.column_id].table_name, set()).add(cols[f.column_id].name)
        for g in d.group_by:
            allowed.setdefault(cols[g].table_name, set()).add(cols[g].name)
        for j in d.joins:
            for cid in (j.left_column_id, j.right_column_id):
                allowed.setdefault(cols[cid].table_name, set()).add(cols[cid].name)
        checked = check_sql(sql, Allowed({k: frozenset(v) for k, v in allowed.items()}), max_rows)
        schema, name = view_names(uid, vid)
        est = create_view(data_engine, schema, name, checked.sql)
        views.mark_built(conn, vid, ver, True, est_rows=est)
        log.tool("create_view", "view built on the data plane", view=str(vid), version=ver, est_rows=est)
    except Exception as e:  # noqa: BLE001 - a rule failure or a build error both end the build
        views.mark_built(conn, vid, ver, False)
        log.decision("view build failed and was marked failed", view=str(vid), version=ver, reason=str(e)[:120])
        from sluice_database.access import _audit  # noqa: PLC0415
        _audit(conn, None, "system", "view.build_failed", "view", vid, {"error": str(e)[:300]})


def handle_access_approved(conn, payload: dict, build_fn) -> UUID | None:
    """An approval becomes a DRAFT knowledge map. An admin publishes it; nothing here changes what a user may do.

    `build_fn(answers, ontology, cells) -> MapDraft` (the map builder agent, or the form-only fallback). A request without Part B
    answers or without a profile cannot get a map: that is recorded in the audit log and the event is done, not retried forever."""
    from sluice_database.access import _audit
    rid, uid = UUID(payload["request_id"]), UUID(payload["user_id"])
    answers, profile = maps.request_answers(conn, rid), maps.profile_for_request(conn, rid)
    log.step("approval received: building a draft map", request=str(rid), user=str(uid))
    if answers is None or profile is None:
        log.decision("no map built", request=str(rid), has_answers=answers is not None, has_profile=profile is not None)
        _audit(conn, None, "system", "map.skipped", "access_request", rid, {"has_answers": answers is not None, "has_profile": profile is not None})
        return None
    collusion_capture.declare_ties(conn, rid, uid)     # named collaborators become declared ties (they widen nobody's approval)
    cells = maps.approved_cells(conn, rid)
    draft = build_fn(answers, maps.ontology(conn), cells)
    for phrase in draft.proposals:
        maps.propose_topic(conn, phrase)
    mid = maps.write_draft_map(conn, uid, profile, draft.declaration, draft.zones, draft.cells, draft.activities)
    log.tool("map_builder", "draft map written (an admin must publish it)", map=str(mid), cells=len(draft.cells), proposals=len(draft.proposals))
    return mid


def explain_flag(conn, flag_id: UUID, explain_fn: Callable[[list[dict]], dict]) -> None:
    """Write the explainer's summary beside the evidence. A failure leaves the flag unexplained; the rules already decided."""
    drift_engine.explain(conn, flag_id, explain_fn)


def handle_view_changed(conn, payload: dict) -> dict | None:
    """The monitor's second event (drift design section 11): a saved view version is diffed and run through R4 and R7."""
    return drift_engine.process_view_change(conn, UUID(payload["view_id"]), int(payload["version"]))
