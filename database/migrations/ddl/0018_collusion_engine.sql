-- schema: monitor
-- Collusion design: which session a received term came from (the relay check needs the sender's session cells).
ALTER TABLE reply_terms ADD COLUMN session_id uuid;

-- Near-copy index (section 6.5). The design keeps these vectors in Qdrant; here they live in Postgres, with a 30-day expiry.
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

-- The monitor recomputes its counters from the window's start, so a replayed batch never double counts.
ALTER TABLE collusion_windows ADD COLUMN started_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE collusion_windows ADD COLUMN extended boolean NOT NULL DEFAULT false;
ALTER TABLE collusion_flags ADD COLUMN merged_from uuid;

-- Declared collaborators on the access form (section 3.4): the people the applicant names by email.
ALTER TABLE access.request_answers ADD COLUMN collaborator_emails text[] NOT NULL DEFAULT '{}';
