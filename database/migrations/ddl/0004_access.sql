-- schema: access
CREATE TABLE access_requests (
  request_id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES users(user_id),
  kind                text NOT NULL DEFAULT 'initial'
                      CHECK (kind IN ('initial','redeclare','renewal')),
  supersedes_id       uuid REFERENCES access_requests(request_id),
  status              text NOT NULL CHECK (status IN
                      ('submitted','under_review','more_info_needed','approved','declined','expired')),
  form_version        text NOT NULL,
  consent_version     text NOT NULL,
  consented_at        timestamptz NOT NULL,
  submitted_at        timestamptz NOT NULL,
  sla_due_at          timestamptz NOT NULL,
  expires_at          timestamptz NOT NULL,           -- raw data expiry, extended while open
  access_duration_months smallint NOT NULL CHECK (access_duration_months IN (1,3,6,12)),
  team_id             uuid REFERENCES teams(team_id),
  current_report_id   uuid,                           -- FK added after risk_reports
  decided_at          timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE request_answers (               -- raw free text; row deleted at expires_at
  request_id        uuid PRIMARY KEY REFERENCES access_requests(request_id),
  domain_topic_id   uuid REFERENCES topics(topic_id),  -- ontology topic (drift design 3.6)
  domain_other      text,
  research_interest text NOT NULL CHECK (char_length(research_interest) <= 300),
  why_data          text NOT NULL,
  research_purpose  text NOT NULL,
  intended_outputs  text[] NOT NULL DEFAULT '{}',     -- aggregates, row_level, export (drift 3.6)
  goal_type         text NOT NULL CHECK (goal_type IN
                    ('publication','thesis','internal_analysis','model_training','benchmark','commercial_product','other')),
  goal_detail       text,
  recent_work_links jsonb NOT NULL DEFAULT '[]',      -- up to 3 URLs
  works_indirect    boolean NOT NULL DEFAULT false,   -- built on supervisor or lab work
  supervisor_name   text,
  supervisor_email  citext,
  supervisor_relation text,
  expires_at        timestamptz NOT NULL
);

CREATE TABLE request_tables (                -- tables ticked on the form
  request_id uuid REFERENCES access_requests(request_id),
  table_id   uuid REFERENCES catalog_tables(table_id),
  PRIMARY KEY (request_id, table_id)
);

CREATE TABLE request_events (                -- status history for SLA and audit; no free text
  event_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  request_id  uuid NOT NULL REFERENCES access_requests(request_id),
  from_status text, to_status text NOT NULL,
  actor_type  text NOT NULL CHECK (actor_type IN ('user','admin','system')),
  actor_id    uuid,
  at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE request_messages (              -- the more-information question and the reply
  message_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  request_id  uuid NOT NULL REFERENCES access_requests(request_id),
  sender      text NOT NULL CHECK (sender IN ('admin','user')),
  body        text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL
);

CREATE TABLE verification_results (
  verification_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  request_id  uuid NOT NULL REFERENCES access_requests(request_id),
  check_type  text NOT NULL CHECK (check_type IN
              ('email_domain','orcid_match','profile','link_authorship','supervisor_confirm','affiliation')),
  status      text NOT NULL CHECK (status IN ('confirmed','failed','not_checked')),
  source      text,
  detail      jsonb NOT NULL DEFAULT '{}',
  checked_by  uuid REFERENCES users(user_id),       -- set when an admin marks it by hand
  checked_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (request_id, check_type, checked_at)
);

CREATE TABLE rubric_versions (
  rubric_version_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL, version int NOT NULL, prompt_ref text NOT NULL,
  llm_model text NOT NULL, embedding_model text NOT NULL,
  active_from timestamptz NOT NULL, UNIQUE (name, version)
);

CREATE TABLE weight_sets (
  weight_set_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  version int NOT NULL UNIQUE,
  component_weights jsonb NOT NULL, band_thresholds jsonb NOT NULL, floor_rules jsonb NOT NULL,
  active_from timestamptz NOT NULL
);

CREATE TABLE risk_reports (
  report_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  request_id  uuid NOT NULL REFERENCES access_requests(request_id),
  rubric_version_id uuid NOT NULL REFERENCES rubric_versions,
  weight_set_id     uuid NOT NULL REFERENCES weight_sets,
  status      text NOT NULL CHECK (status IN ('pending','complete','failed')),
  risk_index  numeric(5,2) CHECK (risk_index BETWEEN 0 AND 100),
  band        text CHECK (band IN ('low','medium','high')),
  confidence  text CHECK (confidence IN ('high','medium','low')),
  consistency_score numeric(4,3), verification_score numeric(4,3),
  exposure_score    numeric(4,3), specificity_score  numeric(4,3),
  floored     boolean NOT NULL DEFAULT false,
  suggested_action text,
  flags       jsonb NOT NULL DEFAULT '[]',
  generated_at timestamptz
);
ALTER TABLE access_requests ADD FOREIGN KEY (current_report_id) REFERENCES risk_reports(report_id);

CREATE TABLE check_results (
  check_result_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  report_id  uuid NOT NULL REFERENCES risk_reports(report_id),
  check_key  text NOT NULL,              -- text, not an enum: the check list is still changing
  group_name text NOT NULL CHECK (group_name IN ('consistency','verification','exposure','specificity')),
  status     text NOT NULL CHECK (status IN ('scored','not_checked')),
  score      numeric(4,3) CHECK (score BETWEEN 0 AND 1),
  evidence   jsonb NOT NULL DEFAULT '{}',   -- quotes user text: follows the 30-day rule
  method     text NOT NULL,
  UNIQUE (report_id, check_key)
);

CREATE TABLE decisions (
  decision_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  subject_type text NOT NULL CHECK (subject_type IN ('access_request','drift_flag','collusion_flag')),
  subject_id   uuid NOT NULL,
  report_id    uuid REFERENCES risk_reports(report_id),
  admin_id     uuid NOT NULL REFERENCES admins(admin_id),
  outcome      text NOT NULL,
  reason_code  text NOT NULL,
  reason_note  text,
  report_snapshot jsonb,                  -- the report as the admin saw it, kept for audit
  decided_at   timestamptz NOT NULL DEFAULT now(),
  CHECK (
    (subject_type = 'access_request' AND outcome IN ('approved','approved_reduced','more_info','declined')) OR
    (subject_type = 'drift_flag'     AND outcome IN ('benign','needs_redeclare','confirmed_drift','false_positive')) OR
    (subject_type = 'collusion_flag' AND outcome IN ('benign_collaboration','needs_declaration','suspected_collusion','confirmed_collusion','false_positive'))
  )
);
CREATE INDEX ON decisions (subject_type, subject_id);

CREATE TABLE user_profiles (               -- written only on approval, never overwritten
  profile_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(user_id),
  version      int  NOT NULL,
  status       text NOT NULL CHECK (status IN ('active','superseded','closed')),
  source_request_id uuid NOT NULL REFERENCES access_requests(request_id),
  decision_id  uuid NOT NULL REFERENCES decisions(decision_id),
  domain_topic_id uuid REFERENCES topics(topic_id),
  interest_tags text[] NOT NULL, intent_summary text NOT NULL, intent_tags text[] NOT NULL,
  goal_type    text NOT NULL,
  knowledge_topics text[] NOT NULL, knowledge_indirect boolean NOT NULL,
  team_id      uuid REFERENCES teams(team_id),
  risk_index numeric(5,2), risk_band text, confidence text, component_scores jsonb,
  embedding_model text NOT NULL,
  vector_refs  jsonb NOT NULL,
  superseded_at timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, version)
);
CREATE UNIQUE INDEX one_active_profile ON user_profiles (user_id) WHERE status = 'active';

CREATE TABLE access_grants (               -- table-level; approval always grants the researcher tier
  grant_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(user_id),
  table_id    uuid NOT NULL REFERENCES catalog_tables(table_id),
  request_id  uuid NOT NULL REFERENCES access_requests(request_id),
  decision_id uuid NOT NULL REFERENCES decisions(decision_id),
  starts_at   timestamptz NOT NULL,
  expires_at  timestamptz NOT NULL,
  revoked_at  timestamptz, revoked_by uuid REFERENCES admins(admin_id), revoke_reason text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  CHECK (expires_at > starts_at)
);
CREATE UNIQUE INDEX one_live_grant ON access_grants (user_id, table_id) WHERE revoked_at IS NULL;

CREATE TABLE request_appeals (             -- a declined applicant can appeal once per decision
  appeal_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  request_id   uuid NOT NULL REFERENCES access_requests(request_id),
  decision_id  uuid NOT NULL UNIQUE REFERENCES decisions(decision_id),   -- the decline being appealed
  appeal_text  text NOT NULL,                -- free text: expires with the request
  status       text NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted','under_review','upheld','overturned')),
  reviewer_id  uuid REFERENCES admins(admin_id),
  reviewer_note text,
  outcome_decision_id uuid REFERENCES decisions(decision_id),            -- set when overturned: the new approval
  submitted_at timestamptz NOT NULL DEFAULT now(),
  decided_at   timestamptz,
  expires_at   timestamptz NOT NULL
);

CREATE FUNCTION appeal_reviewer_differs() RETURNS trigger AS $$
BEGIN
  IF NEW.reviewer_id = (SELECT admin_id FROM access.decisions WHERE decision_id = NEW.decision_id) THEN
    RAISE EXCEPTION 'the appeal reviewer must differ from the admin who decided';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER appeal_reviewer_differs BEFORE INSERT OR UPDATE OF reviewer_id ON request_appeals
  FOR EACH ROW EXECUTE FUNCTION appeal_reviewer_differs();
