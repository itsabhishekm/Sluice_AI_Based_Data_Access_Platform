-- schema: platform
CREATE TABLE guardrail_codes (
  code        text PRIMARY KEY,
  section     text NOT NULL CHECK (section IN ('input','scope','planner','judge','filter','output')),
  check_kind  text NOT NULL CHECK (check_kind IN ('rule','llm')),
  description text NOT NULL
);

CREATE TABLE agent_runs (                      -- the union of the platform and drift run logs
  run_id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  query_id       uuid,
  session_id     uuid,                         -- FK to chat.sessions added in 0007
  user_id        uuid REFERENCES users(user_id),
  actor_role     text CHECK (actor_role IN ('visitor','researcher','admin','system')),
  agent          text NOT NULL,                -- planner, analyzer, create_api, judge, text_to_sql, generator, ...
  model          text NOT NULL,
  prompt_name    text NOT NULL,
  prompt_version text NOT NULL,
  schema_version text,
  input_hash     text NOT NULL,
  output         jsonb,                        -- cleared at 90 days, hash kept
  input_tokens   int, output_tokens int,
  cost_usd       numeric(10,6),
  latency_ms     int,
  loop_count     smallint NOT NULL DEFAULT 0,
  status         text NOT NULL CHECK (status IN ('ok','invalid','retried','failed','blocked')),
  guardrail_code text REFERENCES guardrail_codes(code),
  trace_id       text,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON agent_runs (session_id, created_at);
CREATE INDEX ON agent_runs (agent, created_at);

CREATE TABLE event_outbox (
  event_id    bigserial PRIMARY KEY,
  topic       text NOT NULL,                  -- e.g. 'request.submitted'
  key         text NOT NULL,                  -- ordering key: user_id, request_id, session_id
  payload     jsonb NOT NULL,                 -- ids only, never personal text
  created_at  timestamptz NOT NULL DEFAULT now(),
  available_at timestamptz NOT NULL DEFAULT now(),
  claimed_by  text, claimed_at timestamptz,
  done_at     timestamptz,
  attempts    int NOT NULL DEFAULT 0
);
CREATE INDEX ON event_outbox (available_at) WHERE done_at IS NULL;

CREATE TABLE pipeline_runs (
  run_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  pipeline    text NOT NULL,
  subject_type text NOT NULL, subject_id uuid NOT NULL,
  trigger_event bigint REFERENCES event_outbox(event_id),
  status      text NOT NULL CHECK (status IN ('queued','running','succeeded','failed','dead')),
  step        text,                           -- the step a failed run stopped at
  error       text,
  started_at  timestamptz, finished_at timestamptz,
  UNIQUE (pipeline, subject_type, subject_id, trigger_event)
);

-- Added in code: an event key is its idempotency key, so a duplicate (topic, key) is dropped.
CREATE UNIQUE INDEX event_outbox_topic_key_uq ON event_outbox (topic, key);
