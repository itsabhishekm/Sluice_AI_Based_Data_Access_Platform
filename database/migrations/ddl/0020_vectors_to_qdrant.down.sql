-- schema: monitor
ALTER TABLE session_intents ADD COLUMN embedding double precision[];
ALTER TABLE session_intents ADD COLUMN embedding_model text;
CREATE TABLE rejected_requests (
  request_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(user_id),
  session_id  uuid,
  layer       text NOT NULL,
  embedding   double precision[] NOT NULL,
  embedding_model text NOT NULL,
  rejected_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON rejected_requests (rejected_at);
