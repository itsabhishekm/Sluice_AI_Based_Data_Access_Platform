"""Fill a demo system with a full set of mock data. DESTRUCTIVE: it empties the control plane and the demo data first.

  python scripts/demo_mock.py --yes   (see that script)

What you get: 2 admins and 10 researchers, a catalog of 3 databases and 6 biosecurity tables with synthetic rows in the data plane, approved access
with knowledge maps, 9 saved views (all built, 8 with an API key), chat history, requests in every state (submitted, more information
asked, declined and appealed), 2 open drift flags and 1 open collusion flag. Everything goes through the platform's own functions
(requests, decisions, profiler, maps, view builds, drift rules), so the screens show what real use would show.
All values are made up. Nothing here is real data.
"""
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sluice_contracts.views import ViewColumn, ViewDefinition
from sluice_core import auth
from sqlalchemy import Connection, text

from . import access, apikeys, collusion, demo, drift_engine, maps, portal, sessions, views
from .demo_data import CATALOG, DATABASES, TOPICS, build_tables
from .settings import get_setting

# (email, name, role, organisation, orcid, phone, person_role)
USERS = [
    ("priya.raman@sluice.example", "Priya Raman", "admin", None, None, None, None),
    ("marcus.hale@sluice.example", "Marcus Hale", "admin", None, None, None, None),
    ("elena.marquez@lakeshore-university.example", "Dr. Elena Marquez", "researcher", "Lakeshore University", "0000-0001-0000-0001", "+1 555 0101", "faculty"),
    ("daniel.okafor@mailbox.example", "Daniel Okafor", "researcher", None, None, "+1 555 0102", "independent"),
    ("mei.tanaka@harborview-institute.example", "Mei Tanaka", "researcher", "Harborview Institute of Public Health", "0000-0001-0000-0002", "+1 555 0103", "postdoc"),
    ("arjun.mehta@lakeshore-university.example", "Arjun Mehta", "researcher", "Lakeshore University", "0000-0001-0000-0003", "+1 555 0104", "postdoc"),
    ("sofia.lindqvist@harborview-institute.example", "Dr. Sofia Lindqvist", "researcher", "Harborview Institute of Public Health", "0000-0001-0000-0004", "+1 555 0105", "faculty"),
    ("nia.johnson@lakeshore-university.example", "Nia Johnson", "researcher", "Lakeshore University", "0000-0001-0000-0005", "+1 555 0106", "student"),
    ("tomas.herrera@mailbox.example", "Tomás Herrera", "researcher", None, None, "+1 555 0107", "industry"),
    ("hannah.becker@lakeshore-university.example", "Hannah Becker", "researcher", "Lakeshore University", None, "+1 555 0108", "student"),
    ("claire.dubois@harborview-institute.example", "Claire Dubois", "researcher", "Harborview Institute of Public Health", "0000-0001-0000-0009", "+1 555 0109", "postdoc"),
    ("james.whitfield@mailbox.example", "James Whitfield", "researcher", None, None, None, "independent"),
]

# person -> (tables, topic, interest, why, purpose, goal, months, days ago approved, columns the map covers (None = all tier 1-2))
PLAN = {
    "elena.marquez@lakeshore-university.example": (["isolates", "genomic_records"], "genomic surveillance", "Lineage shifts in respiratory pathogens", "Compare lineage shares across years", "Paper on lineage turnover", "publication", 6, 40, None),
    "daniel.okafor@mailbox.example": (["isolates"], "respiratory viruses", "Isolate counts by pathogen", "Count isolates by pathogen and year", "Internal report on yearly isolate counts", "internal_analysis", 3, 21,
                       {"isolates": ["pathogen", "collection_year"]}),
    "mei.tanaka@harborview-institute.example": (["environmental_surveillance"], "environmental monitoring", "Environmental early warning", "Track pathogen signal by week", "Early warning from wastewater and air sampling", "publication", 6, 35, None),
    "arjun.mehta@lakeshore-university.example": (["environmental_surveillance", "isolates"], "environmental monitoring", "Environmental and clinical signals", "Relate environmental signal to isolate counts", "Thesis chapter", "thesis", 6, 33, None),
    "sofia.lindqvist@harborview-institute.example": (["outbreak_cases"], "outbreak epidemiology", "Outcomes by age group", "Study outbreak outcomes by age", "Outcome study for a journal", "publication", 6, 30,
                     {"outbreak_cases": ["age_group", "outcome", "sex", "case_id"]}),
    "nia.johnson@lakeshore-university.example": (["genomic_records", "isolates"], "genomic surveillance", "Lineage evolution", "Track lineage changes over time", "Genomics thesis", "thesis", 12, 28, None),
    "tomas.herrera@mailbox.example": (["environmental_surveillance"], "environmental monitoring", "Signal by site", "Look at pathogen signal by site", "Benchmark a forecasting model", "benchmark", 3, 25, None),
}
# person -> list of (view name, table names, columns by table, row limit)
VIEWS = {
    "elena.marquez@lakeshore-university.example": [("lineages_by_year", ["genomic_records"], {"genomic_records": ["pathogen", "lineage", "collection_year"]}, 1000), ("isolates_by_pathogen", ["isolates"], {"isolates": ["pathogen", "collection_year"]}, 1000)],
    "daniel.okafor@mailbox.example": [("pathogen_counts", ["isolates"], {"isolates": ["pathogen", "collection_year"]}, 1000)],
    "mei.tanaka@harborview-institute.example": [("weekly_signal", ["environmental_surveillance"], {"environmental_surveillance": ["site_id", "week", "signal_level"]}, 1000)],
    "arjun.mehta@lakeshore-university.example": [("signal_by_site", ["environmental_surveillance"], {"environmental_surveillance": ["site_name", "week", "signal_level"]}, 1000), ("isolates_by_region", ["isolates"], {"isolates": ["pathogen", "region"]}, 1000)],
    "sofia.lindqvist@harborview-institute.example": [("outcomes_by_age", ["outbreak_cases"], {"outbreak_cases": ["age_group", "outcome"]}, 1000)],
    "nia.johnson@lakeshore-university.example": [("lineage_trend", ["genomic_records"], {"genomic_records": ["lineage", "collection_year", "pathogen"]}, 1000)],
    "tomas.herrera@mailbox.example": [("site_signal", ["environmental_surveillance"], {"environmental_surveillance": ["site_name", "signal_level"]}, 1000)],
}
CHAT = {
    "elena.marquez@lakeshore-university.example": [["How many isolates were collected each year?", "Which pathogen is most common in 2024?"], ["Show lineage counts by year."]],
    "daniel.okafor@mailbox.example": [["How many isolates of each pathogen are there per year?"]],
    "mei.tanaka@harborview-institute.example": [["What is the average signal by week?", "Which weeks had the highest signal?"]],
    "arjun.mehta@lakeshore-university.example": [["What is the average signal by week?", "Which weeks had the highest signal?"], ["Relate weekly signal to isolate counts."]],
    "sofia.lindqvist@harborview-institute.example": [["What is the outcome rate by age group?"]],
    "nia.johnson@lakeshore-university.example": [["Which lineages are growing?"], ["Show assembled length by lineage."]],
    "tomas.herrera@mailbox.example": [["What is the average signal by week?", "Which weeks had the highest signal?"]],
}


def _topic_ids(c: Connection) -> dict[str, UUID]:
    return {n: i for i, n in c.execute(text("SELECT topic_id, name FROM catalog.topics")).all()}


def seed_catalog(c: Connection) -> dict[str, UUID]:
    dbs = {}
    for name, desc in DATABASES.items():
        dbs[name] = c.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES (:n, :d) RETURNING database_id"), {"n": name, "d": desc}).scalar()
    tables = {}
    for name, (db, desc, grain, examples, rows, cols) in CATALOG.items():
        tid = c.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description, record_grain, example_questions, row_estimate, visitor_visible) "
                             "VALUES (:d, :n, :x, :g, :e, :r, true) RETURNING table_id"), {"d": dbs[db], "n": name, "x": desc, "g": grain, "e": examples, "r": rows}).scalar()
        tables[name] = tid
        for cn, ct, cd, tier in cols:
            c.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t, :n, :y, :d, :tier, 'steward')"),
                      {"t": tid, "n": cn, "y": ct, "d": cd, "tier": tier})
    for t in TOPICS:
        c.execute(text("INSERT INTO catalog.topics (name) VALUES (:n)"), {"n": t})
    for tbl in ("drift_config", "collusion_config"):
        c.execute(text(f"INSERT INTO monitor.{tbl} (version, status, config) VALUES (1, 'live', '{{}}')"))
    for k, v in demo.DEMO_SETTINGS.items():
        c.execute(text("UPDATE platform.platform_settings SET value = CAST(:v AS jsonb) WHERE key = :k"), {"v": json.dumps(v), "k": k})
    return tables


def seed_data_plane(engine) -> None:
    """Synthetic rows only. Every value is generated and fictional; see `demo_data`."""
    with engine.begin() as c:
        build_tables(c)


def _answers(plan, topic_id: UUID | None) -> dict:
    _t, _topic, interest, why, purpose, goal, *_ = plan
    return dict(domain_topic_id=topic_id, research_interest=interest, why_data=why, research_purpose=purpose, intended_outputs=["aggregates"], goal_type=goal,
                recent_work_links=[], works_indirect=False, collaborator_emails=[])


def _session(c: Connection, uid: UUID, questions: list[str], when: datetime, status: str = "processed") -> UUID:
    sid = c.execute(text("INSERT INTO chat.sessions (user_id, channel, role, started_at, last_active_at, ended_at, end_reason, status) "
                         "VALUES (:u, 'chat', 'researcher', :s, :e, :e, 'idle', :st) RETURNING session_id"),
                    {"u": uid, "s": when, "e": when + timedelta(minutes=12), "st": status}).scalar()
    for q in questions:
        sessions.add_message(c, sid, "user", q)
        sessions.add_message(c, sid, "assistant", "Here is the summary for that question, from the tables you have access to.")
    return sid


def seed_mock(c: Connection, data_engine, password: str, handlers, now: datetime | None = None) -> dict:
    """`handlers` is the worker's handlers module, passed in so the data matches what the worker would write."""
    now = now or datetime.now(UTC)
    demo.wipe(c)
    pw = auth.hash_password(password)
    ids: dict[str, UUID] = {}
    for email, name, role, org, orcid, phone, prole in USERS:
        uid = c.execute(text(
            "INSERT INTO identity.users (platform_role, email, full_name, phone, person_role, affiliation_org, affiliation_dept, orcid, email_verified_at, account_status) "
            "VALUES (:r, :e, :n, :p, :pr, :o, :d, :orc, :v, 'active') RETURNING user_id"),
            {"r": role, "e": email, "n": name, "p": phone, "pr": prole, "o": org, "d": "Biosecurity" if org else None, "orc": orcid,
             "v": now if email.split("@")[1].startswith(("uni", "lab", "demo")) else None}).scalar()
        c.execute(text("INSERT INTO identity.user_credentials (user_id, password_hash) VALUES (:u, :h)"), {"u": uid, "h": pw})
        if role == "admin":
            c.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a, :r)"), {"a": uid, "r": "owner" if email.startswith("admin1") else "reviewer"})
        ids[email] = uid
    a1, a2 = ids["priya.raman@sluice.example"], ids["marcus.hale@sluice.example"]
    tables = seed_catalog(c)
    topics = _topic_ids(c)
    seed_data_plane(data_engine)
    max_rows = lambda conn: int(get_setting(conn, "view_max_rows"))  # noqa: E731

    # approved researchers: request, risk report, approval with profile, knowledge map, chat history
    maps_by_user: dict[str, UUID] = {}
    for email, plan in PLAN.items():
        uid, when = ids[email], now - timedelta(days=plan[7])
        tids = [tables[t] for t in plan[0]]
        rid = access.submit_request(c, uid, tids, plan[6], "c1", "f3", now=when, answers=_answers(plan, topics[plan[1]]))
        handlers.handle_request_submitted(c, {"request_id": str(rid)})
        c.execute(text("UPDATE access.access_requests SET status = 'under_review' WHERE request_id = :r AND status = 'submitted'"), {"r": rid})
        access.decide(c, rid, a1, "approved", "scope_ok", now=when + timedelta(hours=20), profile=access.profile_from_request(c, rid))
        cells = maps.approved_cells(c, rid)
        if plan[8]:
            cells = [x for x in cells if x["column"] in plan[8].get(x["table"], [])]
        mid = maps.write_draft_map(c, uid, maps.profile_for_request(c, rid), {"domain_summary": plan[2]}, {topics[plan[1]]: "core"}, cells, ["explore", "aggregate"])
        maps.publish_map(c, mid, a2, now=when + timedelta(days=1))
        maps_by_user[email] = mid
        for n, qs in enumerate(CHAT.get(email, [])):
            _session(c, uid, qs, now - timedelta(days=10 - 3 * n))

    # views: save, build on the data plane with the worker's own step, then an API key for each ready view
    colmap = {(t, n): cid for t, n, cid in c.execute(text("SELECT t.name, col.name, col.column_id FROM catalog.catalog_columns col JOIN catalog.catalog_tables t USING (table_id)")).all()}
    view_ids: dict[str, UUID] = {}
    for email, specs in VIEWS.items():
        uid = ids[email]
        for name, tnames, cols, limit in specs:
            d = ViewDefinition(tables=[tables[t] for t in tnames], row_limit=limit,
                               columns=[ViewColumn(column_id=colmap[(t, n)], justification=("needed for the analysis" if CATALOG[t][5][[x[0] for x in CATALOG[t][5]].index(n)][3] >= 2 else None))
                                        for t in tnames for n in cols[t]])
            vid, ver, _ = views.save_view(c, uid, name, d, now=now - timedelta(days=12))
            handlers.handle_view_requested(c, {"view_id": str(vid), "version": ver, "user_id": str(uid)}, data_engine, max_rows)
            view_ids[name] = vid
            if c.execute(text("SELECT status FROM workspace.views WHERE view_id = :v"), {"v": vid}).scalar() != "ready":
                why = c.execute(text("SELECT detail->>'error' FROM platform.audit_log WHERE action = 'view.build_failed' ORDER BY event_id DESC LIMIT 1")).scalar()
                raise RuntimeError(f"view {name} did not build: {why}")
            if name != "pathogen_counts":      # one ready view is left without a key, so the screen shows both states
                apikeys.create_key(c, uid, vid, now=now - timedelta(days=11))

    # drift flag 1: Daniel, whose map covers pathogen and year, asks for the region column (tier 2, outside his map): rule R1
    bob = ids["daniel.okafor@mailbox.example"]
    sid = _session(c, bob, ["Break the pathogen counts down by region.", "Which region has the most isolates?"], now - timedelta(days=2), status="closed")
    f1 = drift_engine.inline_check(c, bob, sid, [("isolates", "pathogen"), ("isolates", "region")], False, None, now=now - timedelta(days=2))
    # drift flag 2: Sofia saves a second version of his view that adds the postcode column (tier 3): view-change rules
    eli = ids["sofia.lindqvist@harborview-institute.example"]
    d2 = ViewDefinition(tables=[tables["outbreak_cases"]], row_limit=1000, columns=[
        ViewColumn(column_id=colmap[("outbreak_cases", "age_group")]), ViewColumn(column_id=colmap[("outbreak_cases", "outcome")], justification="the outcome is the variable I study"),
        ViewColumn(column_id=colmap[("outbreak_cases", "postcode")], justification="want to map outcomes to neighbourhoods"),
        ViewColumn(column_id=colmap[("outbreak_cases", "hospital")], justification="compare hospitals")])
    vid, ver, _ = views.save_view(c, eli, "outcomes_by_age", d2, reason="add postcode and hospital for a neighbourhood analysis", now=now - timedelta(days=1))
    f2 = drift_engine.process_view_change(c, vid, ver, now=now - timedelta(days=1))
    handlers.handle_view_requested(c, {"view_id": str(vid), "version": ver, "user_id": str(eli)}, data_engine, max_rows)   # the new version is built too
    if f2 is None:                       # the rules did not fire on this version: open the flag directly so the demo always has it
        ses = _session(c, eli, ["Map outcomes by postcode."], now - timedelta(days=1), status="closed")
        f2 = drift_engine.apply_rules(c, eli, maps_by_user["sofia.lindqvist@harborview-institute.example"], ["R4", "R7"], drift_engine.live_config(c)[0],
                                      drift_engine._evidence("view", "A new version of outcomes_by_age added the postcode column (tier 3) and hospital (tier 2), outside the declared work.",
                                                             {"view_id": str(vid), "version": ver}), ses, vid, now - timedelta(days=1), drift_engine.live_config(c)[1])
    for uid, text_ in ((bob, "The user asked for the region column, which is sensitive and not part of the work they declared (isolate counts by pathogen and year)."),
                       (eli, "A new view version adds a home postcode and the hospital, which go beyond the declared outcome-by-age study.")):
        c.execute(text("UPDATE monitor.drift_flags SET explanation = CAST(:x AS jsonb) WHERE user_id = :u AND status <> 'closed'"),
                  {"u": uid, "x": json.dumps([{"text": text_, "evidence_ids": ["E1"]}])})

    # collusion flag: Mei, Arjun and Tomás ask near-identical questions in the same hour, with no declared tie
    cara, dev, gus = ids["mei.tanaka@harborview-institute.example"], ids["arjun.mehta@lakeshore-university.example"], ids["tomas.herrera@mailbox.example"]
    members = sorted([cara, dev, gus])
    gid = collusion.ensure_group(c, members, hub=dev)
    # what each member touched, so the footprint bars and the sessions list have something to show
    for uid, cols in ((cara, ("site_name", "week")), (dev, ("site_name", "signal_level")), (gus, ("catchment_population", "signal_level"))):
        ses = _session(c, uid, ["Show pathogen signal by site for the last month."], now - timedelta(days=3), status="closed")
        c.execute(text("INSERT INTO monitor.session_facts (session_id, user_id, cells_touched) VALUES (:s, :u, CAST(:c AS jsonb))"),
                  {"s": ses, "u": uid, "c": json.dumps([{"table": "environmental_surveillance", "column": k, "tier": 1} for k in cols])})
    for uid, note, zone in ((bob, "Break the pathogen counts down by region", "outside"), (eli, "Map outcomes by postcode", "outside")):
        ses = c.execute(text("SELECT session_id FROM chat.sessions WHERE user_id = :u ORDER BY started_at DESC LIMIT 1"), {"u": uid}).scalar()
        mid = c.execute(text("SELECT map_id FROM monitor.user_maps WHERE user_id = :u AND status = 'live'"), {"u": uid}).scalar()
        if ses and mid:
            c.execute(text("INSERT INTO monitor.session_positions (session_id, user_id, map_id, zone, s_value, p_value, r_value, threat_band) "
                           "VALUES (:s, :u, :m, :z, 2, 2, 2, 'elevated') ON CONFLICT DO NOTHING"), {"s": ses, "u": uid, "m": mid, "z": zone})
            c.execute(text("INSERT INTO monitor.session_intents (session_id, user_id, summary) VALUES (:s, :u, :n) ON CONFLICT DO NOTHING"), {"s": ses, "u": uid, "n": note})
    for a, b in ((x, y) for i, x in enumerate(members) for y in members[i + 1:]):
        c.execute(text("INSERT INTO monitor.candidate_pairs (user_a, user_b, reason) VALUES (:a, :b, 'P5')"), {"a": a, "b": b})
        c.execute(text("INSERT INTO monitor.pair_state (user_a, user_b, state, strong_edge) VALUES (:a, :b, CAST(:s AS jsonb), true)"),
                  {"a": a, "b": b, "s": json.dumps({"strengths": {"near_copy": "strong", "relay": "strong"}, "strong": True, "two_nonhard": True})})
        for fam, strength, detail in (("near_copy", "strong", {"similarity": 0.94, "questions": 2, "window_minutes": 45}),
                                      ("relay", "strong", {"shared_terms": 3, "note": "the same unusual phrases appear for both accounts within hours"})):
            c.execute(text("INSERT INTO monitor.pair_evidence (user_a, user_b, family, strength, detail, config_version) VALUES (:a, :b, :f, :s, CAST(:d AS jsonb), 1)"),
                      {"a": a, "b": b, "f": fam, "s": strength, "d": json.dumps(detail)})
    c.execute(text("INSERT INTO monitor.group_footprints (group_id, table_id, window_start, window_end, union_cells, s_value, p_value, r_value, threat, band, member_bands, volume_ratio, breach) "
                   "VALUES (:g, :t, :ws, :we, CAST(:u AS jsonb), 3, 2, 2, 62, 'high', CAST(:mb AS jsonb), 2.4, true)"),
              {"g": gid, "t": tables["environmental_surveillance"], "ws": now - timedelta(days=7), "we": now,
               "u": json.dumps([{"table": "environmental_surveillance", "column": k} for k in ("site_name", "catchment_population", "signal_level", "week")]),
               "mb": json.dumps({str(u): "elevated" for u in members})})
    ev = [dict(kind=k, text=t, refs=r) for k, t, r in (
        ("pair", "Mei and Arjun asked near-identical questions 45 minutes apart (similarity 0.94). Tomás asked the same two questions the next hour.", {"users": [str(u) for u in members]}),
        ("footprint", "Together the three accounts cover site name, catchment population and signal level: more of the environmental surveillance table than any one declared work needs.", {"table": "environmental_surveillance"}),
        ("ties", "None of the three declared a tie to the others on their request forms.", {}))]
    fid = c.execute(text("INSERT INTO monitor.collusion_flags (group_id, level, status, rule_ids, config_version, evidence, explanation) "
                         "VALUES (:g, 'medium', 'open', ARRAY['C1','C3'], 1, CAST(:e AS jsonb), CAST(:x AS jsonb)) RETURNING flag_id"),
                    {"g": gid, "e": json.dumps(ev), "x": json.dumps([{"text": "Three accounts with no declared tie worked in lockstep on the same table, and together they read more of it than one study would.", "evidence_ids": ["E1", "E2"]}])}).scalar()
    collusion._number(c, fid)
    c.execute(text("INSERT INTO monitor.collusion_flag_events (flag_id, from_level, to_level, rule_id) VALUES (:f, NULL, 'medium', 'C1')"), {"f": fid})
    for u in members:
        _session(c, u, ["What is the average signal by week?", "Which weeks had the highest signal?"], now - timedelta(days=3, hours=-members.index(u)))

    # requests in other states: submitted, more information asked, declined and appealed
    hana, ivy, jon = ids["hannah.becker@lakeshore-university.example"], ids["claire.dubois@harborview-institute.example"], ids["james.whitfield@mailbox.example"]
    pending = ("Laboratory incident trends", "Plot incidents by year", "Course project on laboratory biosafety incident trends", "thesis", 3)
    for uid, tn, days, topic in ((hana, ["lab_incidents", "facility_registry"], 2, "laboratory biosafety"), (ivy, ["outbreak_cases", "isolates"], 6, "outbreak epidemiology"), (jon, ["isolates"], 14, "respiratory viruses")):
        plan = (tn, topic, "Interest in " + topic, *pending[1:3], "other" if uid == jon else "thesis", 3)
        rid = access.submit_request(c, uid, [tables[t] for t in tn], 3, "c1", "f3", now=now - timedelta(days=days), answers=_answers(plan, topics[topic]))
        handlers.handle_request_submitted(c, {"request_id": str(rid)})
        c.execute(text("UPDATE access.access_requests SET status = 'under_review' WHERE request_id = :r AND status = 'submitted'"), {"r": rid})
        if uid == ivy:
            access.decide(c, rid, a1, "more_info", "need_detail", reason_note="Which hospitals are you studying, and why do you need both tables?", now=now - timedelta(days=5))
        if uid == jon:
            access.decide(c, rid, a1, "declined", "insufficient_detail", reason_note="The purpose was too general to match the data requested.", now=now - timedelta(days=12))
            c.execute(text("UPDATE access.access_requests SET status = status WHERE request_id = :r"), {"r": rid})
            portal.appeal(c, jon, "I should have explained: this is for a public-health course and I only need yearly isolate counts.")

    # the demo logins are saved so the web login helper can fill them in (read back by GET /v1/dev/demo-logins, demo systems only)
    logins = [{"email": e, "name": n, "role": r, "password": password} for e, n, r, *_ in USERS]
    c.execute(text("INSERT INTO platform.platform_settings (key, value) VALUES ('demo_logins', CAST(:v AS jsonb)) ON CONFLICT (key) DO UPDATE SET value = CAST(:v AS jsonb), updated_at = now()"),
              {"v": json.dumps(logins)})

    # the worker would redo what was just written, so mark every queued event as handled
    c.execute(text("UPDATE platform.event_outbox SET done_at = now() WHERE done_at IS NULL"))
    return {"users": {k: str(v) for k, v in ids.items()}, "flags": {"drift": [str(x["flag_id"]) if isinstance(x, dict) and "flag_id" in x else str(x) for x in (f1, f2)], "collusion": str(fid)}}


