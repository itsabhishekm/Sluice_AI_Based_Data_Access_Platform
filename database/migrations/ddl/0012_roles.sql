-- schema: public
-- Database roles from Part 1 ("Database roles and access") and Part 4.
-- All roles are NOLOGIN here. Deployment attaches logins and passwords (see infra/).
-- viewer_<user> roles and per-researcher sandbox schemas are created at run time by the views package.
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['app_rw','detector_rw','analyzer_ro','admin_ro','catalog_ro','create_api'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE 'CREATE ROLE ' || quote_ident(r) || ' NOLOGIN';
    END IF;
  END LOOP;
END $$;

-- catalog_ro: the visitor agent reads catalog_* only, so a sample row cannot reach it.
GRANT USAGE ON SCHEMA catalog TO catalog_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA catalog TO catalog_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA catalog GRANT SELECT ON TABLES TO catalog_ro;

-- analyzer_ro: read-only. In the control plane the admin analyzer sees v_tickets only
-- (the view runs with its owner's rights, so no table grants are needed).
GRANT USAGE ON SCHEMA platform TO analyzer_ro;
GRANT SELECT ON platform.v_tickets TO analyzer_ro;

-- admin_ro: the read-only admin assistant reads every control schema and writes nothing.
GRANT USAGE ON SCHEMA identity, access, catalog, workspace, chat, monitor, platform TO admin_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA identity, access, catalog, workspace, chat, monitor, platform TO admin_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA identity, access, catalog, workspace, chat, monitor, platform
  GRANT SELECT ON TABLES TO admin_ro;

-- detector_rw: writes monitor and reads the rest, so a detector bug cannot touch grants or decisions.
-- Deviation to confirm: it may also INSERT agent_runs, because user_maps and flags reference explainer runs.
GRANT USAGE ON SCHEMA identity, access, catalog, workspace, chat, monitor, platform TO detector_rw;
GRANT SELECT ON ALL TABLES IN SCHEMA identity, access, catalog, workspace, chat, platform TO detector_rw;
GRANT ALL ON ALL TABLES IN SCHEMA monitor TO detector_rw;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA monitor TO detector_rw;
GRANT INSERT ON platform.agent_runs TO detector_rw;
ALTER DEFAULT PRIVILEGES IN SCHEMA monitor GRANT ALL ON TABLES TO detector_rw;
ALTER DEFAULT PRIVILEGES IN SCHEMA monitor GRANT USAGE ON SEQUENCES TO detector_rw;

-- app_rw: the application service role, the only one that writes outside monitor.
GRANT USAGE ON SCHEMA identity, access, catalog, workspace, chat, monitor, platform TO app_rw;
GRANT ALL ON ALL TABLES IN SCHEMA identity, access, catalog, workspace, chat, platform TO app_rw;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA identity, access, catalog, workspace, chat, platform TO app_rw;
GRANT SELECT ON ALL TABLES IN SCHEMA monitor TO app_rw;
-- Deviation to confirm: admins act on flags, maps and rule sets through the API, so app_rw gets
-- narrow column-level writes on those monitor tables and nothing else in monitor.
GRANT UPDATE (status, verdict, decision_id, reviewer, closed_at) ON monitor.drift_flags TO app_rw;
GRANT UPDATE (status, verdict, decision_id, reviewer, closed_at) ON monitor.collusion_flags TO app_rw;
GRANT UPDATE (status, published_by, published_at) ON monitor.user_maps TO app_rw;
GRANT INSERT, UPDATE ON monitor.drift_config, monitor.collusion_config TO app_rw;
ALTER DEFAULT PRIVILEGES IN SCHEMA identity, access, catalog, workspace, chat, platform
  GRANT ALL ON TABLES TO app_rw;
ALTER DEFAULT PRIVILEGES IN SCHEMA identity, access, catalog, workspace, chat, platform
  GRANT USAGE ON SEQUENCES TO app_rw;
-- Append-only tables stay append-only for the application too.
REVOKE UPDATE, DELETE, TRUNCATE ON platform.audit_log FROM app_rw;
REVOKE UPDATE, DELETE, TRUNCATE ON platform.assistant_queries FROM app_rw;

-- create_api: no grants on any control schema. It can only create objects in a per-researcher
-- sandbox schema, and the views package grants CREATE on that schema when it makes it.
