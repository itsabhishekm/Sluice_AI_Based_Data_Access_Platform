-- schema: monitor
CREATE TABLE user_maps (
  map_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES users(user_id),
  profile_id    uuid NOT NULL UNIQUE REFERENCES user_profiles(profile_id),
  version       int  NOT NULL,
  status        text NOT NULL CHECK (status IN ('draft','live','superseded')),
  declaration   jsonb NOT NULL,        -- topics, prior work, data needs, outputs, collaborators
  build_run_id  uuid REFERENCES agent_runs(run_id),
  published_by  uuid REFERENCES admins(admin_id),
  published_at  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, version)
);
CREATE UNIQUE INDEX one_live_map ON user_maps (user_id) WHERE status = 'live';

CREATE TABLE map_topics (
  map_id   uuid REFERENCES user_maps(map_id),
  topic_id uuid REFERENCES topics(topic_id),
  zone     text NOT NULL CHECK (zone IN ('core','adjacent')),
  PRIMARY KEY (map_id, topic_id)
);

CREATE TABLE map_cells (
  map_id             uuid REFERENCES user_maps(map_id),
  column_id          uuid REFERENCES catalog_columns(column_id),
  allowed_activities text[] NOT NULL,
  PRIMARY KEY (map_id, column_id)
);

CREATE TABLE drift_flags (
  flag_id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id           uuid NOT NULL REFERENCES users(user_id),
  map_id            uuid NOT NULL REFERENCES user_maps(map_id),
  level             text NOT NULL CHECK (level IN ('mild','medium','high')),
  status            text NOT NULL CHECK (status IN ('open','monitoring','in_review','closed')),
  rule_ids          text[] NOT NULL,
  config_version    int  NOT NULL REFERENCES drift_config(version),
  opened_session_id uuid NOT NULL REFERENCES chat.sessions(session_id),
  view_id           uuid REFERENCES workspace.views(view_id),   -- view that triggered the flag, if any
  evidence          jsonb NOT NULL,   -- [{id:'E1', text, kind, refs}]
  explanation       jsonb,            -- [{text, evidence_ids:['E1','E3']}]
  explainer_run_id  uuid REFERENCES agent_runs(run_id),
  verdict           text CHECK (verdict IN ('benign','needs_redeclare','confirmed_drift','false_positive')),
  decision_id       uuid REFERENCES decisions(decision_id),
  reviewer          uuid REFERENCES admins(admin_id),
  opened_at         timestamptz NOT NULL DEFAULT now(),
  closed_at         timestamptz
);
CREATE INDEX ON drift_flags (user_id, opened_at DESC);
CREATE INDEX ON drift_flags (status, level) WHERE status <> 'closed';

CREATE TABLE monitor_windows (
  window_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  flag_id          uuid NOT NULL REFERENCES drift_flags(flag_id),
  user_id          uuid NOT NULL REFERENCES users(user_id),
  sessions_target  int NOT NULL,
  sessions_seen    int NOT NULL DEFAULT 0,
  ends_at          timestamptz NOT NULL,
  mild_count int NOT NULL DEFAULT 0, view_change_count int NOT NULL DEFAULT 0,
  sensitive_view_changes int NOT NULL DEFAULT 0, rejection_count int NOT NULL DEFAULT 0,
  status           text NOT NULL CHECK (status IN ('active','clean','escalated'))
);

-- Adopted from the drift design. Columns follow the Part 1 table of what each holds and who writes it.
CREATE TABLE session_facts (
  session_id     uuid PRIMARY KEY REFERENCES chat.sessions(session_id),
  user_id        uuid NOT NULL REFERENCES users(user_id),
  cells_touched  jsonb NOT NULL DEFAULT '[]',
  filters        jsonb NOT NULL DEFAULT '[]',
  activity_types text[] NOT NULL DEFAULT '{}',
  row_count      bigint,
  smallest_group int,
  rejections     jsonb NOT NULL DEFAULT '{}',      -- by layer
  built_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE session_intents (
  session_id   uuid PRIMARY KEY REFERENCES chat.sessions(session_id),
  user_id      uuid NOT NULL REFERENCES users(user_id),
  summary      text NOT NULL,
  topic_ids    uuid[] NOT NULL DEFAULT '{}',
  specificity  numeric(4,3),
  run_id       uuid REFERENCES platform.agent_runs(run_id),
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE session_positions (
  session_id   uuid PRIMARY KEY REFERENCES chat.sessions(session_id),
  user_id      uuid NOT NULL REFERENCES users(user_id),
  map_id       uuid NOT NULL REFERENCES user_maps(map_id),   -- the map the session was judged against
  zone         text NOT NULL CHECK (zone IN ('core','adjacent','outside')),
  s_value      smallint NOT NULL, p_value smallint NOT NULL, r_value smallint NOT NULL,
  threat_band  text NOT NULL,
  necessity_verdict text,
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE flag_events (
  event_id    bigserial PRIMARY KEY,
  flag_id     uuid NOT NULL REFERENCES drift_flags(flag_id),
  from_level  text, to_level text NOT NULL,
  rule_id     text NOT NULL,
  session_id  uuid REFERENCES chat.sessions(session_id),
  at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE view_change_events (
  event_id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  view_id        uuid NOT NULL,
  version        int  NOT NULL,
  columns_added  uuid[] NOT NULL DEFAULT '{}',
  columns_removed uuid[] NOT NULL DEFAULT '{}',
  filter_changed boolean NOT NULL DEFAULT false,
  row_limit_changed boolean NOT NULL DEFAULT false,
  sensitivity_delta int NOT NULL DEFAULT 0,
  cells_outside_map int NOT NULL DEFAULT 0,
  created_at     timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (view_id, version) REFERENCES workspace.view_versions(view_id, version)
);

CREATE TABLE map_expansion_proposals (
  proposal_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  map_id      uuid NOT NULL REFERENCES user_maps(map_id),
  user_id     uuid NOT NULL REFERENCES users(user_id),
  evidence    jsonb NOT NULL,
  status      text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','accepted','rejected')),
  decided_by  uuid REFERENCES admins(admin_id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  decided_at  timestamptz
);
