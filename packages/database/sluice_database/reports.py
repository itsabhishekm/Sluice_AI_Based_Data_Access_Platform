"""Store a risk report and its check results, and move the request to under_review."""
import json
from datetime import UTC, datetime
from uuid import UUID

from sluice_contracts.access import CheckResult, RiskReport
from sqlalchemy import Connection, text


def ensure_defaults(conn: Connection, weights: dict, band_cuts: list[float], rubric_name: str = "rules-v1") -> tuple[UUID, UUID]:
    """Rubric and weight-set rows the report must point at. ASSUMPTION: real rubric and weights come from an admin screen later."""
    rubric = conn.execute(text("SELECT rubric_version_id FROM access.rubric_versions WHERE name = :n AND version = 1"), {"n": rubric_name}).scalar()
    if rubric is None:
        rubric = conn.execute(text("INSERT INTO access.rubric_versions (name, version, prompt_ref, llm_model, embedding_model, active_from) "
                                   "VALUES (:n, 1, 'none', 'none', 'none', now()) RETURNING rubric_version_id"), {"n": rubric_name}).scalar()
    ws = conn.execute(text("SELECT weight_set_id FROM access.weight_sets WHERE version = 1")).scalar()
    if ws is None:
        ws = conn.execute(text("INSERT INTO access.weight_sets (version, component_weights, band_thresholds, floor_rules, active_from) "
                               "VALUES (1, CAST(:w AS jsonb), CAST(:b AS jsonb), CAST(:f AS jsonb), now()) RETURNING weight_set_id"),
                          {"w": json.dumps(weights), "b": json.dumps(band_cuts), "f": json.dumps({"verification_below": 0.3})}).scalar()
    return rubric, ws


def store_report(conn: Connection, request_id: UUID, report: RiskReport, checks: list[CheckResult],
                 rubric_id: UUID, weight_set_id: UUID, now: datetime | None = None) -> UUID:
    now = now or datetime.now(UTC)
    c = report.components
    rid = conn.execute(text(
        "INSERT INTO access.risk_reports (request_id, rubric_version_id, weight_set_id, status, risk_index, band, confidence, "
        "consistency_score, verification_score, exposure_score, specificity_score, floored, suggested_action, flags, generated_at) "
        "VALUES (:r, :rv, :ws, 'complete', :ri, :b, :cf, :c1, :c2, :c3, :c4, :fl, :sa, CAST(:flags AS jsonb), :now) RETURNING report_id"),
        {"r": request_id, "rv": rubric_id, "ws": weight_set_id, "ri": report.risk_index, "b": report.band, "cf": report.confidence,
         "c1": c.consistency, "c2": c.verification, "c3": c.exposure, "c4": c.specificity, "fl": report.floor_applied is not None,
         "sa": report.suggested_action, "flags": json.dumps([m.model_dump() for m in report.missing_items]), "now": now}).scalar()
    for k in checks:
        conn.execute(text("INSERT INTO access.check_results (report_id, check_key, group_name, status, score, evidence, method) "
                          "VALUES (:r, :k, :g, :s, :sc, CAST(:e AS jsonb), :m)"),
                     {"r": rid, "k": k.check_key, "g": k.component, "s": k.status, "sc": k.score,
                      "e": json.dumps([e.model_dump() for e in k.evidence]), "m": k.method})
    conn.execute(text("UPDATE access.access_requests SET current_report_id = :r, status = CASE WHEN status = 'submitted' THEN 'under_review' ELSE status END, updated_at = :now "
                      "WHERE request_id = :q AND status IN ('submitted', 'under_review')"), {"r": rid, "q": request_id, "now": now})
    return rid


def request_facts(conn: Connection, request_id: UUID) -> dict:
    """What the rule-based checks need: the applicant's identity fields and the requested tables' column tiers."""
    u = conn.execute(text("SELECT u.user_id, u.email::text, u.affiliation_org, u.orcid, u.person_role, u.email_verified_at IS NOT NULL "
                          "FROM access.access_requests r JOIN identity.users u USING (user_id) WHERE r.request_id = :r"), {"r": request_id}).one()
    tiers = [t[0] for t in conn.execute(text(
        "SELECT col.tier FROM access.request_tables rt JOIN catalog.catalog_columns col USING (table_id) WHERE rt.request_id = :r"), {"r": request_id})]
    return {"user_id": u[0], "email": u[1], "affiliation_org": u[2], "orcid": u[3], "person_role": u[4], "email_verified": u[5], "tiers": tiers}


def request_text_inputs(conn: Connection, request_id: UUID) -> dict | None:
    """What the profiler's text agent reads: the free-text answers and the names and descriptions of the datasets asked for. Nothing else."""
    a = conn.execute(text("SELECT research_interest, why_data, research_purpose, goal_type, goal_detail FROM access.request_answers WHERE request_id = :r"), {"r": request_id}).first()
    if a is None:
        return None
    ds = [dict(name=n, description=d) for n, d in conn.execute(text(
        "SELECT t.name, t.description FROM access.request_tables rt JOIN catalog.catalog_tables t USING (table_id) WHERE rt.request_id = :r ORDER BY t.name"), {"r": request_id})]
    return dict(answers=dict(interest=a[0], why=a[1], purpose=a[2], goal=a[3], goal_detail=a[4]), datasets=ds)


def review_queue(conn: Connection, status: str = "under_review", limit: int = 100) -> list[dict]:
    """Requests waiting for an admin, oldest first, with the headline numbers of their report."""
    rows = conn.execute(text(
        "SELECT r.request_id, u.email::text, u.full_name, r.status, r.submitted_at, r.sla_due_at, "
        "       rr.risk_index, rr.band, rr.suggested_action "
        "FROM access.access_requests r JOIN identity.users u USING (user_id) "
        "LEFT JOIN access.risk_reports rr ON rr.report_id = r.current_report_id "
        "WHERE r.status = :s ORDER BY r.submitted_at LIMIT :n"), {"s": status, "n": limit}).all()
    return [dict(request_id=str(a), email=b, name=c, status=d, submitted_at=e.isoformat(), sla_due_at=f.isoformat(),
                 risk_index=float(g) if g is not None else None, band=h, suggested_action=i) for a, b, c, d, e, f, g, h, i in rows]


def load_report(conn: Connection, request_id: UUID) -> dict | None:
    """The full report an admin reads before deciding: the four component scores, each check with its evidence, and what is missing."""
    head = conn.execute(text(
        "SELECT r.request_id, r.status, r.access_duration_months, u.email::text, u.full_name, u.affiliation_org, u.person_role, "
        "       rr.report_id, rr.risk_index, rr.band, rr.confidence, rr.consistency_score, rr.verification_score, "
        "       rr.exposure_score, rr.specificity_score, rr.floored, rr.suggested_action, rr.flags, rr.generated_at "
        "FROM access.access_requests r JOIN identity.users u USING (user_id) "
        "LEFT JOIN access.risk_reports rr ON rr.report_id = r.current_report_id WHERE r.request_id = :r"), {"r": request_id}).first()
    if head is None:
        return None
    trows = conn.execute(text(
        "SELECT t.table_id, t.name, d.name, coalesce(s.sensitivity, 'low'), t.row_estimate FROM access.request_tables rt JOIN catalog.catalog_tables t USING (table_id) "
        "JOIN catalog.catalog_databases d USING (database_id) LEFT JOIN catalog.table_sensitivity s USING (table_id) WHERE rt.request_id = :r ORDER BY t.name"),
        {"r": request_id}).all()
    tables = [t[1] for t in trows]
    out = dict(request_id=str(head[0]), status=head[1], months=head[2], applicant=dict(email=head[3], name=head[4], organisation=head[5], role=head[6]),
               tables=tables, report=None)
    out.update(_request_context(conn, request_id))
    out["table_list"] = [dict(table_id=str(a), name=b, database=c, sensitivity=d, rows=e) for a, b, c, d, e in trows]
    if head[7] is None:
        return out
    num = lambda v: float(v) if v is not None else None  # noqa: E731
    checks = conn.execute(text("SELECT check_key, group_name, status, score, evidence, method FROM access.check_results WHERE report_id = :r "
                               "ORDER BY group_name, check_key"), {"r": head[7]}).all()
    ws = conn.execute(text("SELECT w.component_weights, w.band_thresholds FROM access.risk_reports rr JOIN access.weight_sets w USING (weight_set_id) WHERE rr.report_id = :r"),
                      {"r": head[7]}).first()
    out["report"] = dict(weights=ws[0] if ws else None, band_cuts=ws[1] if ws else None,
        report_id=str(head[7]), risk_index=num(head[8]), band=head[9], confidence=head[10],
        components=dict(consistency=num(head[11]), verification=num(head[12]), exposure=num(head[13]), specificity=num(head[14])),
        floor_applied=head[15], suggested_action=head[16], missing_items=head[17], generated_at=head[18].isoformat() if head[18] else None,
        checks=[dict(check_key=a, component=b, status=c, score=num(d), evidence=e, method=m) for a, b, c, d, e, m in checks])
    return out


def _request_context(conn: Connection, request_id: UUID) -> dict:
    """What the applicant wrote, when the clock runs out, and what has been decided or asked so far. An admin reads these beside the scores."""
    r = conn.execute(text("SELECT user_id, submitted_at, sla_due_at FROM access.access_requests WHERE request_id = :r"), {"r": request_id}).first()
    a = conn.execute(text("SELECT research_interest, why_data, research_purpose, goal_type, goal_detail, recent_work_links, works_indirect, "
                          "supervisor_name, supervisor_email::text, supervisor_relation FROM access.request_answers WHERE request_id = :r"), {"r": request_id}).first()
    dec = conn.execute(text("SELECT outcome, reason_code, reason_note, decided_at FROM access.decisions WHERE subject_type = 'access_request' AND subject_id = :r "
                            "ORDER BY decided_at DESC LIMIT 1"), {"r": request_id}).first()
    msgs = [dict(sender=s, body=b, at=t.isoformat()) for s, b, t in conn.execute(text(
        "SELECT sender, body, created_at FROM access.request_messages WHERE request_id = :r ORDER BY created_at"), {"r": request_id})]
    return dict(user_id=str(r[0]), submitted_at=r[1].isoformat(), sla_due_at=r[2].isoformat(), messages=msgs,
                answers=None if a is None else dict(interest=a[0], why=a[1], purpose=a[2], goal=a[3], goal_detail=a[4], links=a[5] or [], works_indirect=a[6],
                                                    supervisor=dict(name=a[7], email=a[8], relation=a[9]) if a[8] else None),
                decision=None if dec is None else dict(outcome=dec[0], reason_code=dec[1], note=dec[2], decided_at=dec[3].isoformat()))
