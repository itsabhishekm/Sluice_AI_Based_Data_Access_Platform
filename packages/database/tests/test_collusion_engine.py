"""Collusion design section 9: a relay hit, a footprint that breaks only in combination, and a team that is not flagged."""
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sluice_database import access, collusion, maps
from sluice_database import collusion_capture as cap
from sluice_database.access import _audit
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)
KEY = b"k" * 32


@pytest.fixture()
def w():
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(URL)
    with eng.connect() as c:
        t = c.begin()
        mk = lambda role, e: c.execute(text("INSERT INTO identity.users (platform_role, email, full_name) VALUES (:r,:e,'x') RETURNING user_id"), {"r": role, "e": e}).scalar()  # noqa: E731
        adm = mk("admin", "a@x.org")
        c.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a,'reviewer')"), {"a": adm})
        db = c.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('d','d') RETURNING database_id")).scalar()
        tb = c.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description) VALUES (:d,'pat','x') RETURNING table_id"), {"d": db}).scalar()
        col = {n: c.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t,:n,'text',:n,:tier,'steward') RETURNING column_id"),
                            {"t": tb, "n": n, "tier": tier}).scalar()
               for n, tier in (("record_key", 1), ("egfr_level", 1), ("zip_code", 2), ("diagnosis_date", 2), ("birth_month", 2))}
        c.execute(text("INSERT INTO monitor.drift_config (version, status, config) VALUES (1,'live','{}')"))
        c.execute(text("INSERT INTO monitor.collusion_config (version, status, config) VALUES (1,'live','{}')"))
        c.execute(text("UPDATE platform.platform_settings SET value='10'::jsonb WHERE key='k_small_cohort'"))
        users = {}
        for name in ("lena", "marco", "priya", "zoe"):
            uid = mk("researcher", f"{name}@x.org")
            rid = access.submit_request(c, uid, [tb], 3, "c", "f", now=NOW)
            access.decide(c, rid, adm, "approved", "ok", now=NOW)
            did = c.execute(text("SELECT decision_id FROM access.decisions WHERE subject_id=:r"), {"r": rid}).scalar()
            prof = c.execute(text("INSERT INTO access.user_profiles (user_id, version, status, source_request_id, decision_id, interest_tags, intent_summary, intent_tags, goal_type, "
                                  "knowledge_topics, knowledge_indirect, embedding_model, vector_refs) VALUES (:u,1,'active',:r,:d,'{}','s','{}','publication','{}',false,'m','{}') RETURNING profile_id"),
                             {"u": uid, "r": rid, "d": did}).scalar()
            topic = c.execute(text("INSERT INTO catalog.topics (name) VALUES (:n) RETURNING topic_id"), {"n": f"topic-{name}"}).scalar()
            mp = maps.write_draft_map(c, uid, prof, {"domain_summary": f"{name} studies things", "intended_outputs": ["aggregates"]}, {topic: "core"},
                                      [dict(column_id=col["record_key"]), dict(column_id=col["egfr_level"])], ["explore", "aggregate"])
            maps.publish_map(c, mp, adm)
            users[name] = uid
        yield dict(c=c, u=users, col=col, tb=tb, adm=adm)
        t.rollback()


def session(w, user, cells, p=3, at=NOW, rows=100):
    """A closed session: facts, position and the audit row the live cell lookup reads."""
    c = w["c"]
    s = c.execute(text("INSERT INTO chat.sessions (user_id, channel, role, started_at) VALUES (:u,'chat','researcher',:n) RETURNING session_id"), {"u": user, "n": at}).scalar()
    tiers = {"record_key": 1, "egfr_level": 1, "zip_code": 2, "diagnosis_date": 2, "birth_month": 2}
    c.execute(text("INSERT INTO monitor.session_facts (session_id, user_id, cells_touched, activity_types, row_count) VALUES (:s,:u,CAST(:c AS jsonb),'{row_level}',:n)"),
              {"s": s, "u": user, "c": json.dumps([{"table": "pat", "column": x, "tier": tiers[x]} for x in cells]), "n": rows})
    mid = c.execute(text("SELECT map_id FROM monitor.user_maps WHERE user_id=:u AND status='live'"), {"u": user}).scalar()
    c.execute(text("INSERT INTO monitor.session_positions (session_id, user_id, map_id, zone, s_value, p_value, r_value, threat_band) VALUES (:s,:u,:m,'core',1,:p,1,'low')"),
              {"s": s, "u": user, "m": mid, "p": p})
    _audit(c, user, "user", "sql.run", None, None, {"session_id": str(s), "tables": ["pat"], "columns": cells, "rows": rows})
    return s


def flag(w, group=None):
    return w["c"].execute(text("SELECT status, level, rule_ids FROM monitor.collusion_flags ORDER BY opened_at DESC LIMIT 1")).first()


# ---- capture ----------------------------------------------------------------------------------------------------------------

def test_term_extraction_drops_stop_words_and_platform_names_and_keeps_code_like_tokens():
    names = frozenset({"egfr level", "egfr", "level"})
    t = cap.extract_terms("Please show the EGFR level for variant xk7q9 in the pangolin cohort", names)
    assert "xk7q9" in t and "pangolin cohort" in t and "pangolin" in t
    assert "the" not in t and "egfr" not in t and "egfr level" not in t and "show" not in t
    assert len(cap.extract_terms(" ".join(f"word{i}x term{i}y" for i in range(300)))) == 200


def test_identifiers_are_stored_only_as_hashes(w):
    c, u = w["c"], w["u"]
    assert cap.record_identifiers(c, u["lena"], {"client_key": "ck-1", "device": "dev-1", "ip": "10.0.0.1"}, KEY, now=NOW) == 3
    stored = {r[0] for r in c.execute(text("SELECT id_hash FROM monitor.identifiers"))}
    assert all(len(h) == 64 for h in stored) and "ck-1" not in " ".join(stored)
    cap.record_identifiers(c, u["lena"], {"client_key": "ck-1"}, KEY, now=NOW + timedelta(hours=1))        # same value again: one row, newer last_seen
    assert c.execute(text("SELECT count(*) FROM monitor.identifiers WHERE kind='client_key'")).scalar() == 1


def test_relay_needs_a_rare_term_a_sender_cell_the_receiver_may_not_use_and_the_right_order(w):
    c, u = w["c"], w["u"]
    s = session(w, u["lena"], ["zip_code"], at=NOW)                                             # Marco is not approved for zip_code
    cap.record_reply(c, u["lena"], s, "The cohort shows variant xk7q9 near the fjordland registry", KEY, now=NOW)
    assert cap.check_question(c, u["marco"], "tell me about the qzv8 panel", KEY, now=NOW + timedelta(hours=6)) == []           # no shared term
    hits = cap.check_question(c, u["marco"], "what is variant xk7q9 in the fjordland registry", KEY, now=NOW + timedelta(hours=6))
    assert len(hits) == 1 and hits[0]["strength"] == "strong" and "xk7q9" in hits[0]["terms"]                                 # two or more distinct terms
    assert c.execute(text("SELECT reason FROM monitor.candidate_pairs")).scalar() == "P4"
    assert cap.check_question(c, u["marco"], "again variant xk7q9", KEY, now=NOW + timedelta(hours=7)) == []                  # he has typed it now: never counts again


def test_relay_is_not_flagged_for_colleagues_old_replies_or_common_terms(w):
    c, u = w["c"], w["u"]
    ok = session(w, u["lena"], ["egfr_level"], at=NOW)                                           # Marco is approved for egfr_level
    cap.record_reply(c, u["lena"], ok, "the xk7q9 variant is interesting", KEY, now=NOW)
    assert cap.check_question(c, u["marco"], "about xk7q9", KEY, now=NOW + timedelta(hours=1)) == []                          # same approved cells
    old = session(w, u["lena"], ["zip_code"], at=NOW)
    cap.record_reply(c, u["lena"], old, "the mm3z1 marker", KEY, now=NOW)
    assert cap.check_question(c, u["priya"], "about mm3z1", KEY, now=NOW + timedelta(hours=80)) == []                         # older than 72 hours
    for name in ("marco", "priya", "zoe"):                                                       # a term four accounts received is common, not rare
        cap.record_reply(c, u[name], session(w, u[name], ["zip_code"]), "the common9 marker", KEY, now=NOW)
    cap.record_reply(c, u["lena"], old, "the common9 marker", KEY, now=NOW)
    assert cap.check_question(c, c.execute(text("SELECT user_id FROM identity.users WHERE email='a@x.org'")).scalar(), "about common9", KEY, now=NOW + timedelta(hours=1)) == []


def test_near_copy_after_rejection_within_24_hours(w, qdrant):
    c, u = w["c"], w["u"]
    cap.record_rejection(c, u["lena"], None, "guardrail", [1.0, 0.0, 0.0], "m", NOW)
    assert cap.check_request(c, u["marco"], [0.99, 0.05, 0.0], "m", now=NOW + timedelta(hours=2))[0]["similarity"] >= 0.9
    assert cap.check_request(c, u["priya"], [0.0, 1.0, 0.0], "m", now=NOW + timedelta(hours=2)) == []
    assert cap.check_request(c, u["zoe"], [1.0, 0.0, 0.0], "m", now=NOW + timedelta(hours=30)) == []                           # too late
    assert cap.check_request(c, u["lena"], [1.0, 0.0, 0.0], "m", now=NOW + timedelta(hours=1)) == []                           # her own request


# ---- the worked example ------------------------------------------------------------------------------------------------------

def test_day1_relay_opens_a_mild_flag_day2_footprint_makes_it_high(w):
    c, u = w["c"], w["u"]
    s = session(w, u["lena"], ["record_key", "zip_code"], at=NOW - timedelta(hours=8))
    cap.record_reply(c, u["lena"], s, "the registry holds variant xk7q9 in the fjordland set", KEY, now=NOW - timedelta(hours=6))
    cap.check_question(c, u["marco"], "what is variant xk7q9 in the fjordland set", KEY, now=NOW)
    out = collusion.run_batch(c, NOW)
    assert out["groups"] == 1 and out["opened"] == 1
    assert flag(w)[:3] == ("monitoring", "mild", ["C1"])
    assert c.execute(text("SELECT status FROM monitor.collusion_windows")).scalar() == "active"
    # day 2: each pulls the record key and one tier 2 column; together they break the combined-footprint check
    session(w, u["marco"], ["record_key", "diagnosis_date"], at=NOW + timedelta(days=1))
    session(w, u["lena"], ["record_key", "zip_code"], at=NOW + timedelta(days=1))
    out = collusion.run_batch(c, NOW + timedelta(days=1))
    assert out["changed"] == 1
    status, level, rules = flag(w)
    assert (status, level) == ("in_review", "high") and {"C1", "C3", "C4", "C5"} <= set(rules)
    ledger = c.execute(text("SELECT band, breach, member_bands FROM monitor.group_footprints ORDER BY created_at DESC")).first()
    assert ledger[0] == "high" and ledger[1] is True and set(ledger[2].values()) == {"elevated"}
    assert c.execute(text("SELECT status FROM monitor.collusion_windows")).scalar() == "escalated"
    ev = c.execute(text("SELECT evidence FROM monitor.collusion_flags")).scalar()
    assert [e["id"] for e in ev] == [f"E{i + 1}" for i in range(len(ev))]


def test_a_declared_team_with_only_context_is_not_flagged(w):
    c, u = w["c"], w["u"]
    a, b = sorted((u["lena"], u["marco"]), key=str)
    c.execute(text("INSERT INTO monitor.declared_ties (user_a, user_b, source) VALUES (:a,:b,'form')"), {"a": a, "b": b})
    session(w, u["lena"], ["record_key", "egfr_level"])
    session(w, u["marco"], ["record_key", "egfr_level"])
    out = collusion.run_batch(c, NOW)
    assert out["candidates"] >= 1 and out["groups"] == 0 and flag(w) is None            # a tie makes a candidate pair, never a link


def test_shared_device_is_hard_evidence_only_with_another_family_and_busy_networks_are_ignored(w):
    c, u = w["c"], w["u"]
    for name in ("lena", "marco"):
        cap.record_identifiers(c, u[name], {"device": "dev-9"}, KEY, now=NOW)
    out = collusion.run_batch(c, NOW)
    assert out["strong_edges"] == 1 and out["groups"] == 1 and flag(w) is None           # a hard edge links them, but C2 needs another family
    for name in ("priya", "zoe", "lena"):                                                 # an office network shared by more than id_max accounts
        cap.record_identifiers(c, u[name], {"ip": "office-net"}, KEY, now=NOW)
    cap.record_identifiers(c, u["marco"], {"ip": "office-net"}, KEY, now=NOW)
    collusion.run_batch(c, NOW)
    assert c.execute(text("SELECT count(*) FROM monitor.pair_evidence WHERE family='identity' AND strength='weak'")).scalar() == 0


def test_clean_window_closes_with_no_verdict_and_a_quiet_one_is_extended_once(w):
    c, u = w["c"], w["u"]
    s = session(w, u["lena"], ["zip_code"], at=NOW - timedelta(hours=8))
    cap.record_reply(c, u["lena"], s, "variant xk7q9 and fjordland", KEY, now=NOW - timedelta(hours=6))
    cap.check_question(c, u["marco"], "variant xk7q9 and fjordland", KEY, now=NOW)
    collusion.run_batch(c, NOW)
    session(w, u["lena"], ["record_key"], at=NOW + timedelta(days=3))
    assert collusion.run_batch(c, NOW + timedelta(days=15))["closed"] == 1
    assert c.execute(text("SELECT status, verdict FROM monitor.collusion_flags")).one() == ("closed", None)       # not a verdict
    assert "C10" in [r[0] for r in c.execute(text("SELECT rule_id FROM monitor.collusion_flag_events"))]
    c.execute(text("DELETE FROM monitor.collusion_flag_events")); c.execute(text("DELETE FROM monitor.collusion_windows")); c.execute(text("DELETE FROM monitor.collusion_flags"))  # noqa: E702


def test_new_evidence_family_in_a_window_makes_it_medium(w, qdrant):
    c, u = w["c"], w["u"]
    s = session(w, u["lena"], ["zip_code"], at=NOW - timedelta(hours=8))
    cap.record_reply(c, u["lena"], s, "variant xk7q9 and fjordland", KEY, now=NOW - timedelta(hours=6))
    cap.check_question(c, u["marco"], "variant xk7q9 and fjordland", KEY, now=NOW)
    collusion.run_batch(c, NOW)
    cap.record_rejection(c, u["lena"], None, "filter", [1.0, 0.0], "m", NOW + timedelta(days=1))
    cap.check_request(c, u["marco"], [1.0, 0.0], "m", now=NOW + timedelta(days=1, hours=1))
    collusion.run_batch(c, NOW + timedelta(days=1, hours=2))
    status, level, rules = flag(w)
    assert (status, level) == ("in_review", "medium") and "C7" in rules


def test_a_failing_model_step_marks_the_flag_needs_manual_not_clean(w):
    c, u = w["c"], w["u"]
    s = session(w, u["lena"], ["zip_code"], at=NOW - timedelta(hours=8))
    cap.record_reply(c, u["lena"], s, "variant xk7q9 and fjordland", KEY, now=NOW - timedelta(hours=6))
    cap.check_question(c, u["marco"], "variant xk7q9 and fjordland", KEY, now=NOW)
    seen = {}
    collusion.run_batch(c, NOW, judge_fn=lambda members, ties, fams: seen.update(m=members, f=fams) or 1 / 0)
    assert "needs_manual" in {e["kind"] for e in c.execute(text("SELECT evidence FROM monitor.collusion_flags")).scalar()}
    assert seen["f"] == ["relay"] and all("terms" not in str(m) and "xk7q9" not in str(m) for m in seen["m"])      # the judge never sees terms
    assert {"member", "domain_summary", "core_topics", "intended_outputs"} == set(seen["m"][0])


def test_judge_and_explainer_write_notes_that_cannot_change_the_level(w):
    c, u = w["c"], w["u"]
    s = session(w, u["lena"], ["zip_code"], at=NOW - timedelta(hours=8))
    cap.record_reply(c, u["lena"], s, "variant xk7q9 and fjordland", KEY, now=NOW - timedelta(hours=6))
    cap.check_question(c, u["marco"], "variant xk7q9 and fjordland", KEY, now=NOW)
    collusion.run_batch(c, NOW, judge_fn=lambda m, t, f: {"plausibility": "not_plausible", "reason": "unrelated", "overlapping_topics": [], "missing_declaration": False},
                        explain_fn=lambda ev: {"summary": "relay seen", "cited_evidence_ids": [ev[0]["id"]]})
    row = c.execute(text("SELECT level, explanation FROM monitor.collusion_flags")).one()
    assert row[0] == "mild" and row[1]["cited_evidence_ids"] == ["E1"]
    assert "shared_purpose" in {e["kind"] for e in c.execute(text("SELECT evidence FROM monitor.collusion_flags")).scalar()}


def test_signatures_cohorts_and_movement_signals_are_context_only(w):
    c, u = w["c"], w["u"]
    assert collusion.rebuild_signatures(c, NOW) == 4
    cells = [w["col"]["record_key"], w["col"]["egfr_level"]]
    c.execute(text("UPDATE monitor.signatures SET column_ids = :c WHERE user_id = ANY(:u)"), {"c": cells, "u": [u["lena"], u["marco"], u["priya"], u["zoe"]]})
    c.execute(text("UPDATE monitor.signatures SET topic_ids = (SELECT topic_ids FROM monitor.signatures WHERE user_id=:a) WHERE user_id = :b"), {"a": u["lena"], "b": u["marco"]})
    _, cfg = collusion.live_config(c)
    assert collusion.rebuild_cohorts(c, NOW, cfg) == 1 and c.execute(text("SELECT count(*) FROM monitor.cohort_members")).scalar() == 2
    topic = c.execute(text("INSERT INTO catalog.topics (name) VALUES ('shared outside topic') RETURNING topic_id")).scalar()
    for name, hours in (("priya", 0), ("zoe", 5)):
        s = session(w, u[name], ["record_key"], at=NOW + timedelta(hours=hours))
        mid = c.execute(text("SELECT map_id FROM monitor.user_maps WHERE user_id=:u AND status='live'"), {"u": u[name]}).scalar()
        c.execute(text("INSERT INTO monitor.session_entries (session_id, user_id, map_id, kind, ref_id, zone, first_for_user) VALUES (:s,:u,:m,'topic',:t,'outside',true)"), {"s": s, "u": u[name], "m": mid, "t": topic})
    c.execute(text("UPDATE monitor.signatures SET topic_ids = (SELECT topic_ids FROM monitor.signatures WHERE user_id=:a) WHERE user_id = :b"), {"a": u["priya"], "b": u["zoe"]})
    out = collusion.run_batch(c, NOW + timedelta(days=1))
    assert out["candidates"] >= 1 and flag(w) is None                                   # movement picks candidates (P7) and never opens a flag
    assert "P7" in {r[0] for r in c.execute(text("SELECT reason FROM monitor.candidate_pairs"))}
    hit = collusion.movement_between(c, u["priya"], u["zoe"], NOW - timedelta(days=1), cfg)
    assert hit and hit["co_movement"] and hit["lead_follow"]


def test_declared_collaborators_become_ties_and_retention_hashes_old_relay_terms(w):
    c, u = w["c"], w["u"]
    rid = access.submit_request(c, u["priya"], [w["tb"]], 3, "c", "f", now=NOW + timedelta(days=100),
                                answers=dict(research_interest="x", why_data="y", research_purpose="z", goal_type="publication", intended_outputs=["aggregates"],
                                             collaborator_emails=["zoe@x.org", "nobody@x.org"]))
    assert cap.declare_ties(c, rid, u["priya"]) == 1
    assert c.execute(text("SELECT source FROM monitor.declared_ties")).scalar() == "form"
    s = session(w, u["lena"], ["zip_code"])
    cap.record_reply(c, u["lena"], s, "variant xk7q9 and fjordland", KEY, now=NOW)
    cap.check_question(c, u["marco"], "variant xk7q9 and fjordland", KEY, now=NOW + timedelta(hours=1))
    assert "xk7q9" in json.dumps(c.execute(text("SELECT detail FROM monitor.pair_evidence")).scalar())
    out = collusion.expire(c, NOW + timedelta(days=100))
    assert out["terms_hashed"] == 1 and "xk7q9" not in json.dumps(c.execute(text("SELECT detail FROM monitor.pair_evidence")).scalar())
    assert out["terms"] >= 1


# ---- volume check (4.2) and shadow mode (14.3) -----------------------------------------------------------------------------

def test_volume_check_is_off_without_pull_limits_and_breaches_when_the_group_passes_one_limit_while_each_stays_under_80_percent(w):
    c, u = w["c"], w["u"]
    session(w, u["lena"], ["record_key"], at=NOW - timedelta(hours=3), rows=600)
    session(w, u["marco"], ["record_key"], at=NOW - timedelta(hours=2), rows=600)
    users = [u["lena"], u["marco"]]
    fp = collusion.group_footprints(c, users, NOW, collusion.live_config(c)[1])
    assert fp[0]["volume_ratio"] is None and fp[0]["volume_breach"] is False          # no limits: only the sensitivity check runs
    c.execute(text("UPDATE access.access_grants SET pull_limit_rows = 1000 WHERE user_id = ANY(:u)"), {"u": users})
    fp = collusion.group_footprints(c, users, NOW, collusion.live_config(c)[1])
    assert fp[0]["volume_ratio"] == 1.2 and fp[0]["volume_breach"] is True and fp[0]["breach"] is True
    assert fp[0]["sensitivity_breach"] is False
    session(w, u["lena"], ["record_key"], at=NOW - timedelta(hours=1), rows=300)         # Lena alone is now at 0.9 of her limit
    fp = collusion.group_footprints(c, users, NOW, collusion.live_config(c)[1])
    assert fp[0]["volume_breach"] is False


def test_shadow_version_runs_beside_live_hides_its_results_and_records_disagreement(w):
    c, u = w["c"], w["u"]
    assert collusion.run_shadow(c, NOW, 1) is None                                       # no shadow version: nothing happens
    s = session(w, u["lena"], ["record_key", "zip_code"], at=NOW - timedelta(hours=8))
    cap.record_reply(c, u["lena"], s, "the registry holds variant xk7q9 in the fjordland set", KEY, now=NOW - timedelta(hours=6))
    cap.check_question(c, u["marco"], "what is variant xk7q9 in the fjordland set", KEY, now=NOW)
    c.execute(text("INSERT INTO monitor.collusion_config (version, status, config) VALUES (2, 'shadow', CAST(:c AS jsonb))"), {"c": json.dumps({"footprint_days": 1})})
    out = collusion.run_batch(c, NOW)
    assert out["shadow"]["version"] == 2 and out["shadow"]["groups"] == 1
    flags_before = c.execute(text("SELECT count(*) FROM monitor.collusion_flags")).scalar()
    rows = c.execute(text("SELECT shadow, config_version, shadow_level, live_level, disagrees FROM monitor.collusion_shadow_results")).all()
    assert len(rows) == 1 and rows[0][0] is True and rows[0][1] == 2 and rows[0][3] == "mild"
    # the shadow run never writes a flag: the only flag is the live one
    assert flags_before == 1 and flag(w)[1] == "mild"


# ---- near-copy vectors in Qdrant, with Postgres as the fallback ----------------------------------------------------------------

class FakeQdrant:
    """The handful of Qdrant REST calls the near-copy index uses, held in memory."""

    def __init__(self, fail=False):
        import httpx
        self.points, self.fail, self.created = [], fail, 0
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle), timeout=5.0)

    def handle(self, request):
        import httpx
        import numpy as np
        if self.fail:
            return httpx.Response(500)
        path, body = request.url.path, (json.loads(request.content) if request.content else {})
        if request.method == "GET":
            return httpx.Response(200 if self.created else 404, json={})
        if request.method == "PUT" and path.endswith("/points"):
            self.points += body["points"]
            return httpx.Response(200, json={"result": {}})
        if request.method == "PUT":
            self.created += 1
            return httpx.Response(200, json={"result": True})
        if path.endswith("/points/delete"):
            lt = body["filter"]["must"][0]["range"]["lt"]
            self.points = [p for p in self.points if p["payload"]["at"] >= lt]
            return httpx.Response(200, json={"result": {}})
        must, must_not = body["filter"]["must"], body["filter"]["must_not"]
        model, rng, me = must[0]["match"]["value"], must[1]["range"], must_not[0]["match"]["value"]
        v = np.array(body["vector"])
        hits = []
        for p in self.points:
            e, pl = np.array(p["vector"]), p["payload"]
            cos = float(e @ v / (np.linalg.norm(e) * np.linalg.norm(v)))
            if pl["model"] == model and pl["user_id"] != me and rng["gt"] < pl["at"] <= rng["lte"] and cos >= body["score_threshold"]:
                hits.append({"score": cos, "payload": pl})
        return httpx.Response(200, json={"result": hits})


@pytest.fixture()
def qdrant():
    from sluice_database import near_copy
    fake = FakeQdrant()
    near_copy.configure(near_copy.QdrantIndex("http://qdrant:6333", "near_copy", client=fake.client))
    yield fake
    near_copy.configure(None)


def test_near_copy_lives_in_qdrant_only(w, qdrant):
    c, u = w["c"], w["u"]
    cap.record_rejection(c, u["lena"], None, "filter", [1.0, 0.0, 0.0], "m", now=NOW - timedelta(hours=2))
    assert len(qdrant.points) == 1 and qdrant.created == 1
    assert c.execute(text("SELECT to_regclass('monitor.rejected_requests')")).scalar() is None     # no Postgres copy: the table is gone
    assert "text" not in json.dumps(qdrant.points[0]["payload"]) and set(qdrant.points[0]["payload"]) == {"user_id", "session_id", "layer", "model", "at"}
    hits = cap.check_request(c, u["marco"], [0.99, 0.05, 0.0], "m", now=NOW)
    assert len(hits) == 1 and hits[0]["rejected_user"] == str(u["lena"]) and hits[0]["similarity"] >= 0.9
    assert cap.check_request(c, u["lena"], [0.99, 0.05, 0.0], "m", now=NOW) == []               # never matches itself
    assert cap.check_request(c, u["marco"], [0.0, 1.0, 0.0], "m", now=NOW) == []                # not similar
    assert cap.check_request(c, u["marco"], [0.99, 0.05, 0.0], "other-model", now=NOW) == []    # vectors of other models are never compared


def test_a_qdrant_outage_never_fails_capture_and_expiry_clears_old_points(w, qdrant):
    c, u = w["c"], w["u"]
    cap.record_rejection(c, u["lena"], None, "filter", [1.0, 0.0, 0.0], "m", now=NOW - timedelta(hours=2))
    qdrant.fail = True
    cap.record_rejection(c, u["priya"], None, "guardrail", [0.0, 1.0, 0.0], "m", now=NOW - timedelta(hours=1))   # Qdrant is down: no error, nothing kept
    assert cap.check_request(c, u["marco"], [1.0, 0.0, 0.01], "m", now=NOW) == []               # the check finds nothing, and never raises
    qdrant.fail = False
    assert len(qdrant.points) == 1
    collusion.expire(c, NOW + timedelta(days=31))
    assert qdrant.points == []


def test_without_qdrant_capture_and_check_do_nothing(w):
    from sluice_database import near_copy
    near_copy.configure(None)
    c, u = w["c"], w["u"]
    cap.record_rejection(c, u["lena"], None, "filter", [1.0, 0.0, 0.0], "m", now=NOW)
    assert cap.check_request(c, u["marco"], [1.0, 0.0, 0.0], "m", now=NOW) == []


def test_session_intent_vector_goes_to_qdrant_and_not_to_postgres(w, qdrant):
    from sluice_database import facts, near_copy
    from sluice_database.near_copy import IntentIndex
    c, u = w["c"], w["u"]
    near_copy.configure(near_copy.current(), IntentIndex("http://qdrant:6333", "session_intents", client=qdrant.client))
    s = session(w, u["lena"], ["zip_code"], at=NOW - timedelta(hours=3))
    assert facts.write_session_intent(c, s, u["lena"], "looked at zip codes", [], "broad", [0.1, 0.2, 0.3], "m")
    assert len(qdrant.points) == 1 and set(qdrant.points[0]["payload"]) == {"user_id", "session_id", "model", "at"}
    cols = {r[0] for r in c.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema='monitor' AND table_name='session_intents'"))}
    assert "embedding" not in cols and "embedding_model" not in cols


# ---- admin copilot tools (design 8) and map change proposals ----------------------------------------------------------------

def _flagged_group(w):
    c, u = w["c"], w["u"]
    s = session(w, u["lena"], ["record_key", "zip_code"], at=NOW - timedelta(hours=8))
    cap.record_reply(c, u["lena"], s, "the registry holds variant xk7q9 in the fjordland set", KEY, now=NOW - timedelta(hours=6))
    cap.check_question(c, u["marco"], "what is variant xk7q9 in the fjordland set", KEY, now=NOW)
    collusion.run_batch(c, NOW)
    return c.execute(text("SELECT flag_id, group_id FROM monitor.collusion_flags")).first()


def test_copilot_tools_are_scoped_to_the_group_and_never_return_terms_text_or_raw_ids(w):
    from sluice_database import copilot_tools
    c, u = w["c"], w["u"]
    flag_id, gid = _flagged_group(w)
    assert copilot_tools.group_of_flag(c, flag_id) == gid
    t = copilot_tools.GroupTools(c, gid)
    g = t.call("get_group", {})
    assert g["ok"] and g["members"] == ["member-1", "member-2"] and g["flag"]["level"] == "mild" and t.evidence_ids(g) == {"E1"}
    pe = t.call("get_pair_evidence", {"member_a": "member-1", "member_b": "member-2"})
    assert pe["ok"] and pe["evidence"][0]["family"] == "relay" and pe["evidence"][0]["term_count"] >= 2
    blob = json.dumps([g, pe, t.call("get_member_map", {"member": "member-1"}), t.call("get_footprint", {})], default=str)
    assert "xk7q9" not in blob and "fjordland" not in blob and str(u["lena"]) not in blob and "lena@x.org" not in blob
    assert t.call("get_member_map", {"member": "member-1"})["domain_summary"].endswith("studies things")


def test_copilot_tools_refuse_other_groups_unknown_tools_and_extra_arguments(w):
    from sluice_database import copilot_tools
    _, gid = _flagged_group(w)
    t = copilot_tools.GroupTools(w["c"], gid)
    for name, args in (("get_group", {"group_id": str(gid)}), ("get_member_map", {"member": "member-9"}), ("get_member_map", {"user": "x"}),
                       ("drop_flag", {}), ("get_footprint", {"table": "pat", "limit": 5})):
        out = t.call(name, args)
        assert out == {"ok": False, "code": "invalid_argument", "message": out["message"]}


def test_a_copilot_run_is_logged_to_agent_runs_with_a_hash_of_the_question(w):
    from sluice_database import copilot_tools
    copilot_tools.log_run(w["c"], w["adm"], "why was this flagged?", [{"tool": "get_group", "ok": True}], "ok", {"answer": "a"})
    row = w["c"].execute(text("SELECT agent, actor_role, loop_count, status, input_hash, output FROM platform.agent_runs")).first()
    assert row[:4] == ("collusion_copilot", "admin", 1, "ok") and "why was" not in json.dumps(row[5]) and len(row[4]) == 64


def test_map_proposals_can_be_rejected_or_accepted_and_accepting_a_topic_makes_it_core(w):
    from sluice_database import maps
    c, u, adm = w["c"], w["u"], w["adm"]
    mid = c.execute(text("SELECT map_id FROM monitor.user_maps WHERE user_id = :u AND status = 'live'"), {"u": u["lena"]}).scalar()
    topic = c.execute(text("INSERT INTO catalog.topics (name) VALUES ('nephrology') RETURNING topic_id")).scalar()
    c.execute(text("INSERT INTO monitor.map_topics (map_id, topic_id, zone) VALUES (:m, :t, 'adjacent')"), {"m": mid, "t": topic})
    ev = json.dumps({"reason": "recurring_adjacent_topic", "topics": [str(topic)], "session_ids": ["a", "b", "c"]})
    pid = c.execute(text("INSERT INTO monitor.map_expansion_proposals (map_id, user_id, evidence) VALUES (:m, :u, CAST(:e AS jsonb)) RETURNING proposal_id"), {"m": mid, "u": u["lena"], "e": ev}).scalar()
    listed = maps.list_proposals(c)
    assert listed[0]["topics"] == ["nephrology"] and listed[0]["sessions"] == 3 and listed[0]["email"] == "lena@x.org"
    assert maps.decide_proposal(c, pid, adm, True, "ok") == {"status": "accepted", "topics_added": 1}
    assert c.execute(text("SELECT zone FROM monitor.map_topics WHERE map_id = :m AND topic_id = :t"), {"m": mid, "t": topic}).scalar() == "core"
    assert maps.list_proposals(c) == [] and maps.list_proposals(c, "accepted")[0]["proposal_id"] == str(pid)
    with pytest.raises(Exception, match="already decided"):
        maps.decide_proposal(c, pid, adm, False)
    p2 = c.execute(text("INSERT INTO monitor.map_expansion_proposals (map_id, user_id, evidence) VALUES (:m, :u, CAST(:e AS jsonb)) RETURNING proposal_id"),
                   {"m": mid, "u": u["lena"], "e": json.dumps({"reason": "needs_redeclare", "flag_id": "x"})}).scalar()
    assert maps.decide_proposal(c, p2, adm, False) == {"status": "rejected", "topics_added": 0}


def test_an_unknown_stored_candidate_reason_is_corrected_not_fatal(w):
    c, a, b = w["c"], w["u"]["lena"], w["u"]["marco"]
    x, y = cap.pair_of(a, b)
    c.execute(text("INSERT INTO monitor.candidate_pairs (user_a, user_b, reason) VALUES (:a, :b, 'near_copy')"), {"a": x, "b": y})
    cap.ensure_candidate(c, a, b, "P5")
    assert c.execute(text("SELECT reason FROM monitor.candidate_pairs WHERE user_a = :a AND user_b = :b"), {"a": x, "b": y}).scalar() == "P5"
