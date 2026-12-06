import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sluice_contracts.views import ViewColumn, ViewDefinition
from sluice_core.errors import SluiceError
from sluice_database import access, apikeys, collusion, facts, views
from sluice_database.access import PROFILE_KEYS  # noqa: F401
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)
PROFILE = dict(interest_tags=[], intent_summary="s", intent_tags=[], goal_type="publication", knowledge_topics=[], knowledge_indirect=False,
               embedding_model="stub", vector_refs={})


@pytest.fixture()
def w():
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    with create_engine(URL).connect() as c:
        t = c.begin()

        def user(role, email):
            return c.execute(text("INSERT INTO identity.users (platform_role, email, full_name) VALUES (:r,:e,:n) RETURNING user_id"),
                             {"r": role, "e": email, "n": email.split("@")[0]}).scalar()
        res, other, adm = user("researcher", "r@x.org"), user("researcher", "o@x.org"), user("admin", "a@x.org")
        c.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a,'reviewer')"), {"a": adm})
        db = c.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('d','d') RETURNING database_id")).scalar()
        tb = c.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description) VALUES (:d,'samples','x') RETURNING table_id"), {"d": db}).scalar()
        col = c.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t,'species','text','x',1,'steward') RETURNING column_id"), {"t": tb}).scalar()
        rid = access.submit_request(c, res, [tb], 3, "c", "f", now=NOW)
        access.decide(c, rid, adm, "approved", "ok", now=NOW, profile=PROFILE)
        yield dict(c=c, res=res, other=other, adm=adm, tb=tb, col=col, rid=rid)
        t.rollback()


def vdef(w, limit=50):
    return ViewDefinition(tables=[w["tb"]], columns=[ViewColumn(column_id=w["col"])], row_limit=limit)


def test_save_view_versions_and_idempotence(w):
    c = w["c"]
    vid, ver, changed = views.save_view(c, w["res"], "mine", vdef(w), now=NOW)
    assert (ver, changed) == (1, True)
    assert views.save_view(c, w["res"], "mine", vdef(w), now=NOW)[1:] == (1, False)       # same definition: nothing new
    assert views.save_view(c, w["res"], "mine", vdef(w, 99), now=NOW)[1:] == (2, True)    # an edit needs no reason; a default is recorded
    assert views.get_definition(c, vid, 2).row_limit == 99


def test_view_needs_an_approved_profile(w):
    with pytest.raises(SluiceError) as e:
        views.save_view(w["c"], w["other"], "x", vdef(w), now=NOW)
    assert e.value.code == "step_incomplete"


def test_build_request_marks_building_and_emits_one_event_then_ready(w):
    c = w["c"]
    vid, ver, _ = views.save_view(c, w["res"], "mine", vdef(w), now=NOW)
    views.request_build(c, vid, w["res"])
    views.request_build(c, vid, w["res"])                                              # second call is a no-op
    assert c.execute(text("SELECT count(*) FROM platform.event_outbox WHERE topic='view.requested'")).scalar() == 1
    views.mark_built(c, vid, ver, True, est_rows=500, now=NOW)
    assert views.view_info(c, vid)["status"] == "ready"
    with pytest.raises(SluiceError):
        views.request_build(c, vid, w["other"])                                        # not their view


def test_stale_build_result_is_ignored(w):
    c = w["c"]
    vid, v1, _ = views.save_view(c, w["res"], "mine", vdef(w), now=NOW)
    views.save_view(c, w["res"], "mine", vdef(w, 99), reason="r", now=NOW)
    views.mark_built(c, vid, v1, True)
    assert views.view_info(c, vid)["status"] == "draft"


def test_grant_sync_suspends_and_restores_views(w):
    c = w["c"]
    vid, ver, _ = views.save_view(c, w["res"], "mine", vdef(w), now=NOW)
    views.mark_built(c, vid, ver, True)
    assert views.sync_view_grants(c, NOW + timedelta(days=1)) == {"suspended": 0, "restored": 0}
    assert views.sync_view_grants(c, NOW + timedelta(days=200)) == {"suspended": 1, "restored": 0}     # grants expired
    assert views.view_info(c, vid)["status"] == "suspended"
    assert views.sync_view_grants(c, NOW + timedelta(days=1)) == {"suspended": 0, "restored": 1}


def test_api_key_lifecycle(w):
    c = w["c"]
    vid, ver, _ = views.save_view(c, w["res"], "mine", vdef(w), now=NOW)
    with pytest.raises(SluiceError) as e:
        apikeys.create_key(c, w["res"], vid, now=NOW)                                  # view not ready yet
    assert e.value.code == "step_incomplete"
    views.mark_built(c, vid, ver, True)
    kid, plain = apikeys.create_key(c, w["res"], vid, ttl_days=10, now=NOW)
    assert plain.startswith("sluice_")
    stored = c.execute(text("SELECT key_prefix, key_hash FROM workspace.api_keys WHERE key_id=:k"), {"k": kid}).one()
    assert plain not in stored[1] and stored[0] == plain[:8]                           # only a hash is stored
    assert apikeys.verify_key(c, plain, now=NOW + timedelta(days=1))["view_id"] == vid
    for bad, now in [("sluice_wrong", NOW), (None, NOW), (plain, NOW + timedelta(days=11))]:
        with pytest.raises(SluiceError) as e:
            apikeys.verify_key(c, bad, now=now)
        assert e.value.code == "unauthenticated"
    c.execute(text("UPDATE workspace.views SET status='suspended' WHERE view_id=:v"), {"v": vid})
    with pytest.raises(SluiceError) as e:
        apikeys.verify_key(c, plain, now=NOW)
    assert e.value.code == "forbidden"
    c.execute(text("UPDATE workspace.views SET status='ready' WHERE view_id=:v"), {"v": vid})
    with pytest.raises(SluiceError):
        apikeys.revoke_key(c, kid, w["other"])
    apikeys.revoke_key(c, kid, w["res"])
    with pytest.raises(SluiceError):
        apikeys.verify_key(c, plain, now=NOW)


def test_collusion_groups_are_one_per_member_set(w):
    c = w["c"]
    g1 = collusion.ensure_group(c, [w["res"], w["other"]])
    assert collusion.ensure_group(c, [w["other"], w["res"]]) == g1
    assert collusion.ensure_group(c, [w["res"], w["other"], w["adm"]]) != g1


# ---- knowledge maps and trajectory ------------------------------------------------------------------------------

ANSWERS = dict(research_interest="egfr", why_data="compare levels", research_purpose="paper on EGFR", goal_type="publication",
               intended_outputs=["aggregates", "row_level"], recent_work_links=[], works_indirect=False)


def test_profile_embeds_only_the_described_purpose_and_stores_it_in_qdrant(w):
    import json

    import httpx
    from sluice_database import near_copy
    c = w["c"]
    points = []

    def fake(request):
        body = json.loads(request.content) if request.content else {}
        if request.method == "GET":
            return httpx.Response(200 if points else 404, json={})
        if request.url.path.endswith("/points"):
            points.extend(body["points"])
        return httpx.Response(200, json={"result": True})
    near_copy.configure(None, None, near_copy.ProfileIndex("http://qdrant:6333", "user_profiles", client=httpx.Client(transport=httpx.MockTransport(fake))))
    seen = []

    def embed(texts):
        seen.extend(texts)
        return [[0.1, 0.2, 0.3] for _ in texts], "stub-embed"
    try:
        third = _new_user_for_maps(c, "p-embed")
        rid = access.submit_request(c, third, [w["tb"]], 3, "c", "f", now=NOW, answers=ANSWERS)
        prof = access.profile_from_request(c, rid, embed)
        assert seen == ["paper on EGFR"]                                              # only the purpose they described was embedded
        assert prof["embedding_model"] == "stub-embed" and prof["vector_refs"]["collection"] == "user_profiles"
        assert len(points) == 1 and points[0]["id"] == prof["vector_refs"]["point_id"] and set(points[0]["payload"]) == {"user_id", "request_id", "model", "at"}
        near_copy.configure(None)                                                     # no Qdrant: the profile is still written, without a vector
        again = access.profile_from_request(c, rid, embed)
        assert again["embedding_model"] == "none" and again["vector_refs"] == {}
    finally:
        near_copy.configure(None)


def test_part_b_answers_are_validated_and_make_a_profile(w):
    c = w["c"]
    third = _new_user_for_maps(c, "p1")
    rid = access.submit_request(c, third, [w["tb"]], 3, "c", "f", now=NOW, answers=ANSWERS)
    profile = access.profile_from_request(c, rid)
    assert profile["goal_type"] == "publication" and profile["intent_summary"] == "paper on EGFR"
    assert access.profile_from_request(c, w["rid"]) is None                     # the fixture's request has no answers
    for bad in ({**ANSWERS, "why_data": " "}, {**ANSWERS, "goal_type": "fun"}, {**ANSWERS, "intended_outputs": []},
                {**ANSWERS, "intended_outputs": ["everything"]}, {**ANSWERS, "recent_work_links": ["a", "b", "c", "d"]}):
        other = _new_user_for_maps(c, f"bad{len(str(bad))}{id(bad)}")
        with pytest.raises(SluiceError) as e:
            access.submit_request(c, other, [w["tb"]], 3, "c", "f", now=NOW, answers=bad)
        assert e.value.code in ("step_incomplete", "bad_request")


def _new_user_for_maps(c, n):
    return c.execute(text("INSERT INTO identity.users (platform_role, email, full_name) VALUES ('researcher', :e, 'x') RETURNING user_id"), {"e": f"{n}@x.org"}).scalar()


def test_draft_map_is_built_once_published_by_an_admin_and_supersedes_the_old_one(w):
    from sluice_database import maps
    c = w["c"]
    prof = c.execute(text("SELECT profile_id FROM access.user_profiles WHERE user_id=:u"), {"u": w["res"]}).scalar()
    topic = c.execute(text("INSERT INTO catalog.topics (name) VALUES ('oncology') RETURNING topic_id")).scalar()
    sens = c.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t,'dob','text','x',3,'steward') RETURNING column_id"), {"t": w["tb"]}).scalar()
    cells = maps.approved_cells(c, w["rid"])
    assert {x["column"] for x in cells} == {"species"} and sens not in {x["column_id"] for x in cells}          # tier 3 never an approved cell
    m1 = maps.write_draft_map(c, w["res"], prof, {"topics": []}, {topic: "core"}, cells, ["explore", "aggregate"])
    assert maps.write_draft_map(c, w["res"], prof, {"topics": []}, {topic: "core"}, cells, ["explore"]) == m1     # same approval, same map
    d = maps.map_detail(c, m1)
    assert d["status"] == "draft" and d["topics"][0]["name"] == "oncology" and d["cells"][0]["activities"] == ["explore", "aggregate"]
    assert maps.list_maps(c, "draft")[0]["map_id"] == str(m1) and maps.list_maps(c, "live") == []
    maps.publish_map(c, m1, w["adm"])
    assert maps.map_detail(c, m1)["status"] == "live"
    with pytest.raises(SluiceError) as e:
        maps.publish_map(c, m1, w["adm"])                                                                       # already live
    assert e.value.code == "request_open"
    with pytest.raises(SluiceError):
        maps.publish_map(c, uuid4(), w["adm"])
    assert maps.propose_topic(c, "Quantum  Gravity") == maps.propose_topic(c, "quantum gravity")
    assert [t["name"] for t in maps.ontology(c)] == ["oncology"]                                               # a proposal stays out of the ontology


def test_a_session_is_placed_on_the_live_map_and_its_entries_are_recorded(w):
    from sluice_database import maps, positions
    c = w["c"]
    c.execute(text("INSERT INTO monitor.drift_config (version, status, config) VALUES (1,'live','{}')"))
    c.execute(text("UPDATE platform.platform_settings SET value='10'::jsonb WHERE key='k_small_cohort'"))
    prof = c.execute(text("SELECT profile_id FROM access.user_profiles WHERE user_id=:u"), {"u": w["res"]}).scalar()
    onc = c.execute(text("INSERT INTO catalog.topics (name) VALUES ('oncology') RETURNING topic_id")).scalar()
    vir = c.execute(text("INSERT INTO catalog.topics (name) VALUES ('virology') RETURNING topic_id")).scalar()
    zip_ = c.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t,'zip','text','x',2,'steward') RETURNING column_id"), {"t": w["tb"]}).scalar()
    mid = maps.write_draft_map(c, w["res"], prof, {}, {onc: "core"}, [dict(column_id=w["col"])], ["explore", "aggregate"])

    def session(cells, acts, smallest=None, topics=()):
        s = c.execute(text("INSERT INTO chat.sessions (user_id, channel, role, started_at) VALUES (:u,'chat','researcher',:n) RETURNING session_id"), {"u": w["res"], "n": NOW}).scalar()
        facts.write_session_facts(c, s, w["res"], cells, [], acts, 10, smallest)
        if topics:
            c.execute(text("INSERT INTO monitor.session_intents (session_id, user_id, summary, topic_ids) VALUES (:s,:u,'x',:t)"), {"s": s, "u": w["res"], "t": list(topics)})
        return s
    s0 = session([{"table": "samples", "column": "species", "tier": 1}], ["aggregate"])
    assert positions.resolve_session(c, s0) is None                                  # no live map yet: nothing to judge against
    maps.publish_map(c, mid, w["adm"])
    out = positions.resolve_session(c, s0)
    assert out["zone"] == "core" and out["T"] == 1 and out["band"] == "low"
    assert positions.resolve_session(c, s0) is None                                  # placed once
    s1 = session([{"table": "samples", "column": "species", "tier": 1}, {"table": "samples", "column": "zip", "tier": 2}], ["row_level"], smallest=4, topics=[onc, vir])
    out = positions.resolve_session(c, s1)
    assert out["zone"] == "outside" and (out["S"], out["P"], out["R"]) == (3, 4, 1) and out["band"] == "elevated"
    rows = {(k, z, f) for k, z, f in c.execute(text("SELECT kind, zone, first_for_user FROM monitor.session_entries WHERE session_id=:s"), {"s": s1})}
    assert rows == {("cell", "core", False), ("cell", "outside", True), ("topic", "core", True), ("topic", "outside", True)}
    s2 = session([{"table": "samples", "column": "zip", "tier": 2}], ["aggregate"])
    positions.resolve_session(c, s2)
    assert c.execute(text("SELECT first_for_user FROM monitor.session_entries WHERE session_id=:s"), {"s": s2}).scalar() is False   # entered before
    assert zip_ is not None


def test_assistant_scope_is_the_selected_view_only(w):
    """The data assistant may read only the tables and columns of the view on screen, no more rows than its limit, and only for the owner."""
    c = w["c"]
    c.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t,'year','int','x',1,'steward')"), {"t": w["tb"]})
    vid, ver, _ = views.save_view(c, w["res"], "mine", vdef(w, 77), now=NOW)
    with pytest.raises(SluiceError) as e:
        views.scope(c, w["res"], vid)
    assert e.value.code == "bad_request"                             # a view that is not ready is not readable
    views.mark_built(c, vid, ver, True)
    cols, limit = views.scope(c, w["res"], vid)
    assert cols == {"samples": {"species"}} and limit == 77          # the second column of the table is not in the view, so not in scope
    with pytest.raises(SluiceError) as e:
        views.scope(c, w["other"], vid)
    assert e.value.code == "not_found"                               # someone else's view
    with pytest.raises(SluiceError):
        views.scope(c, w["res"], uuid4())
