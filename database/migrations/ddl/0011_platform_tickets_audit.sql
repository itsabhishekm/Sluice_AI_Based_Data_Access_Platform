-- schema: platform
CREATE TABLE ticket_assignments (
  ticket_type text NOT NULL CHECK (ticket_type IN ('access','drift','collusion','appeal')),
  ref_id      uuid NOT NULL,
  assignee_id uuid REFERENCES admins(admin_id),
  assigned_by uuid REFERENCES admins(admin_id),
  assigned_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ticket_type, ref_id)
);

CREATE VIEW v_tickets AS                       -- level is mild, medium or high everywhere
SELECT 'access'::text AS ticket_type, r.request_id AS ref_id, r.user_id,
       CASE WHEN r.status IN ('submitted','under_review') THEN 'open'
            WHEN r.status = 'more_info_needed' THEN 'awaiting_user' ELSE 'closed' END AS status,
       CASE rr.band WHEN 'low' THEN 'mild' WHEN 'medium' THEN 'medium' WHEN 'high' THEN 'high' END AS level,
       r.submitted_at AS opened_at, r.decided_at AS closed_at
FROM access_requests r LEFT JOIN risk_reports rr ON rr.report_id = r.current_report_id
UNION ALL
SELECT 'drift', f.flag_id, f.user_id, f.status, f.level, f.opened_at, f.closed_at FROM drift_flags f
UNION ALL                                      -- one row per group member
SELECT 'collusion', f.flag_id, m.user_id, f.status, f.level, f.opened_at, f.closed_at
FROM collusion_flags f JOIN collusion_group_members m USING (group_id)
UNION ALL
SELECT 'appeal', a.appeal_id, r.user_id,
       CASE WHEN a.status IN ('submitted','under_review') THEN 'open' ELSE 'closed' END,
       NULL, a.submitted_at, a.decided_at
FROM request_appeals a JOIN access_requests r USING (request_id);

CREATE TABLE user_enforcements (
  enforcement_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES users(user_id),
  action          text NOT NULL CHECK (action IN ('throttle','suspend','redeclare')),
  decision_id     uuid NOT NULL REFERENCES decisions(decision_id),   -- no decision, no enforcement
  status          text NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','approved','rejected','applied','lifted')),
  action_store_ref text UNIQUE,         -- id in the external store; makes its callback idempotent
  requested_by    uuid NOT NULL REFERENCES admins(admin_id),
  requested_at    timestamptz NOT NULL DEFAULT now(),
  status_changed_at timestamptz,
  lifted_at       timestamptz, lifted_by uuid REFERENCES admins(admin_id),
  reason          text
);
CREATE UNIQUE INDEX one_open_enforcement ON user_enforcements (user_id, action)
  WHERE status IN ('pending','approved','applied');

CREATE TABLE generated_sql (                   -- every statement and the filter's decision
  sql_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id        uuid NOT NULL REFERENCES agent_runs(run_id),
  query_id      uuid, subquery_id uuid,
  scope         text NOT NULL CHECK (scope IN ('catalog','sample','view','admin')),
  view_id       uuid REFERENCES views(view_id),         -- set when scope = 'view'
  sql_text      text NOT NULL,
  filter_result text NOT NULL CHECK (filter_result IN ('passed','blocked')),
  filter_code   text REFERENCES guardrail_codes(code),
  row_count     int,
  executed_at   timestamptz
);
CREATE INDEX ON generated_sql (view_id, executed_at) WHERE view_id IS NOT NULL;

CREATE TABLE audit_log (                       -- append-only
  event_id    bigserial PRIMARY KEY,
  actor_id    uuid,
  actor_type  text NOT NULL CHECK (actor_type IN ('user','admin','system')),
  action      text NOT NULL,
  target_type text,
  target_id   uuid,
  detail      jsonb NOT NULL DEFAULT '{}',
  at          timestamptz NOT NULL DEFAULT now()
);
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM PUBLIC;

CREATE TABLE assistant_queries (               -- every question to the admin assistant, with the admin's name
  query_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  admin_id     uuid NOT NULL REFERENCES admins(admin_id),
  run_id       uuid REFERENCES agent_runs(run_id),
  page_context text,                           -- for example 'flag:F-2041' or 'views'
  question     text NOT NULL,
  sources      jsonb NOT NULL DEFAULT '[]',    -- [{type, id, label}] the records the answer was read from
  created_at   timestamptz NOT NULL DEFAULT now()
);
REVOKE UPDATE, DELETE ON assistant_queries FROM PUBLIC;

CREATE TABLE platform_settings (
  key        text PRIMARY KEY,
  value      jsonb NOT NULL,
  updated_by uuid REFERENCES admins(admin_id),
  updated_at timestamptz NOT NULL DEFAULT now()
);
