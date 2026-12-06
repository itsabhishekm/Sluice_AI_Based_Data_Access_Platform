-- schema: monitor
-- Adopted from the collusion design. Columns follow the Part 1 table of what each holds.
-- Retention (see Part 1): identifiers 30 days after last seen, terms 90 days, pairs 90 days after update,
-- evidence 12 months (relay terms hashed 90 days after the flag closes), cohorts 12 months.
CREATE TABLE cohorts (
  cohort_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  computed_on date NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE cohort_members (
  cohort_id uuid REFERENCES cohorts(cohort_id),
  user_id   uuid REFERENCES users(user_id),
  PRIMARY KEY (cohort_id, user_id)
);

CREATE TABLE identifiers (
  user_id         uuid NOT NULL REFERENCES users(user_id),
  kind            text NOT NULL CHECK (kind IN ('client_key','device','ip')),
  id_hash         text NOT NULL,
  hash_key_version int NOT NULL,
  first_seen      timestamptz NOT NULL DEFAULT now(),
  last_seen       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, kind, id_hash)
);
CREATE TABLE identifier_stats (
  kind          text NOT NULL,
  id_hash       text NOT NULL,
  hash_key_version int NOT NULL,
  account_count int NOT NULL,
  last_seen     timestamptz NOT NULL,
  PRIMARY KEY (kind, id_hash, hash_key_version)
);

CREATE TABLE reply_terms (
  user_id   uuid NOT NULL REFERENCES users(user_id),
  term_hash text NOT NULL,
  first_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, term_hash)
);
CREATE TABLE question_terms (
  user_id   uuid NOT NULL REFERENCES users(user_id),
  term_hash text NOT NULL,
  first_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, term_hash)
);
CREATE TABLE term_stats (
  term_hash     text PRIMARY KEY,
  account_count int NOT NULL,
  last_seen     timestamptz NOT NULL
);

CREATE TABLE candidate_pairs (
  user_a     uuid NOT NULL REFERENCES users(user_id),
  user_b     uuid NOT NULL REFERENCES users(user_id),
  reason     text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_a, user_b),
  CHECK (user_a < user_b)
);
CREATE TABLE pair_state (
  user_a     uuid NOT NULL,
  user_b     uuid NOT NULL,
  state      jsonb NOT NULL DEFAULT '{}',
  strong_edge boolean NOT NULL DEFAULT false,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_a, user_b),
  FOREIGN KEY (user_a, user_b) REFERENCES candidate_pairs(user_a, user_b),
  CHECK (user_a < user_b)
);
CREATE TABLE pair_evidence (
  evidence_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_a         uuid NOT NULL,
  user_b         uuid NOT NULL,
  family         text NOT NULL CHECK (family IN ('relay','footprint','identity','near_copy','same_region','drift_match')),
  strength       text NOT NULL CHECK (strength IN ('weak','strong','hard')),
  detail         jsonb NOT NULL DEFAULT '{}',   -- relay terms in plain text only until hashed, see retention
  config_version int NOT NULL REFERENCES collusion_config(version),  -- which rule set fired the signal
  created_at     timestamptz NOT NULL DEFAULT now(),
  terms_hashed_at timestamptz,
  FOREIGN KEY (user_a, user_b) REFERENCES candidate_pairs(user_a, user_b)
);
CREATE INDEX ON pair_evidence (user_a, user_b);

CREATE TABLE collusion_groups (
  group_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  hub_user_id uuid REFERENCES users(user_id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE collusion_group_members (
  group_id uuid REFERENCES collusion_groups(group_id),
  user_id  uuid REFERENCES users(user_id),
  is_hub   boolean NOT NULL DEFAULT false,
  PRIMARY KEY (group_id, user_id)
);

CREATE TABLE signatures (
  user_id     uuid NOT NULL REFERENCES users(user_id),
  map_id      uuid NOT NULL REFERENCES user_maps(map_id),
  topic_ids   uuid[] NOT NULL,
  column_ids  uuid[] NOT NULL,
  computed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, map_id)
);

CREATE TABLE declared_ties (
  user_a     uuid NOT NULL REFERENCES users(user_id),
  user_b     uuid NOT NULL REFERENCES users(user_id),
  source     text NOT NULL CHECK (source IN ('form','member_join','admin_verdict')),
  request_id uuid REFERENCES access_requests(request_id),
  decision_id uuid REFERENCES decisions(decision_id),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_a, user_b),
  CHECK (user_a < user_b)
);

CREATE TABLE group_footprints (
  footprint_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  group_id     uuid NOT NULL REFERENCES collusion_groups(group_id),
  table_id     uuid NOT NULL REFERENCES catalog_tables(table_id),
  window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
  union_cells  jsonb NOT NULL,
  s_value smallint NOT NULL, p_value smallint NOT NULL, r_value smallint NOT NULL,
  threat       int NOT NULL,
  band         text NOT NULL CHECK (band IN ('low','elevated','high')),
  member_bands jsonb NOT NULL,
  volume_ratio numeric,
  breach       boolean NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON group_footprints (group_id, window_end DESC);

CREATE TABLE collusion_flags (
  flag_id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  group_id         uuid NOT NULL REFERENCES collusion_groups(group_id),
  level            text NOT NULL CHECK (level IN ('mild','medium','high')),
  status           text NOT NULL CHECK (status IN ('open','monitoring','in_review','closed')),
  rule_ids         text[] NOT NULL,
  config_version   int  NOT NULL REFERENCES collusion_config(version),
  evidence         jsonb NOT NULL,
  explanation      jsonb,
  explainer_run_id uuid REFERENCES agent_runs(run_id),
  verdict          text CHECK (verdict IN ('benign_collaboration','needs_declaration',
                   'suspected_collusion','confirmed_collusion','false_positive')),
  decision_id      uuid REFERENCES decisions(decision_id),
  reviewer         uuid REFERENCES admins(admin_id),
  opened_at        timestamptz NOT NULL DEFAULT now(),
  closed_at        timestamptz
);
CREATE INDEX ON collusion_flags (status, level) WHERE status <> 'closed';

CREATE TABLE collusion_flag_events (
  event_id   bigserial PRIMARY KEY,
  flag_id    uuid NOT NULL REFERENCES collusion_flags(flag_id),
  from_level text, to_level text NOT NULL,
  rule_id    text NOT NULL,
  at         timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE collusion_windows (
  window_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  flag_id     uuid NOT NULL REFERENCES collusion_flags(flag_id),
  group_id    uuid NOT NULL REFERENCES collusion_groups(group_id),
  ends_at     timestamptz NOT NULL,
  counters    jsonb NOT NULL DEFAULT '{}',
  status      text NOT NULL CHECK (status IN ('active','clean','escalated'))
);
