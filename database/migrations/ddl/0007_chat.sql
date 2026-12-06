-- schema: chat
CREATE TABLE sessions (
  session_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid REFERENCES users(user_id),           -- null for visitors
  channel     text NOT NULL CHECK (channel IN ('chat','api')),
  role        text NOT NULL CHECK (role IN ('visitor','researcher','admin')),
  api_key_id  uuid REFERENCES api_keys(key_id),         -- set when channel = 'api'
  view_id     uuid REFERENCES views(view_id),           -- the view the analyzer is scoped to; null before a view exists
  started_at  timestamptz NOT NULL DEFAULT now(),
  last_active_at timestamptz NOT NULL DEFAULT now(),   -- added in code: the idle closer needs it
  ended_at    timestamptz,
  end_reason  text CHECK (end_reason IN ('idle','explicit','max_length')),
  status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed','processed'))
);
CREATE INDEX ON sessions (user_id, started_at DESC);
CREATE INDEX ON sessions (status) WHERE status <> 'processed';

CREATE TABLE chat_messages (
  message_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id  uuid NOT NULL REFERENCES sessions(session_id),
  query_id    uuid,
  turn        int  NOT NULL,
  sender      text NOT NULL CHECK (sender IN ('user','assistant')),
  content     text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (session_id, turn, sender)
);

CREATE TABLE episodic_memory (
  memory_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id  uuid NOT NULL REFERENCES sessions(session_id),
  user_id     uuid NOT NULL REFERENCES users(user_id),
  summary     text NOT NULL,
  tables_used uuid[] NOT NULL DEFAULT '{}',
  outcome     text,
  created_at  timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE platform.agent_runs ADD FOREIGN KEY (session_id) REFERENCES chat.sessions(session_id);
