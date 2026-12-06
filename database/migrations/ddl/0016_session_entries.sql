-- schema: monitor
-- Trajectory: for each processed session, the topics and cells it entered and the zone each resolved to on the user's live map.
-- first_for_user marks the first time this user ever entered that topic or cell, which is what the movement signals compare.
CREATE TABLE session_entries (
  session_id     uuid NOT NULL REFERENCES chat.sessions(session_id),
  user_id        uuid NOT NULL REFERENCES identity.users(user_id),
  map_id         uuid NOT NULL REFERENCES user_maps(map_id),
  kind           text NOT NULL CHECK (kind IN ('topic','cell')),
  ref_id         uuid NOT NULL,                 -- topic_id or column_id
  zone           text NOT NULL CHECK (zone IN ('core','adjacent','outside')),
  first_for_user boolean NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (session_id, kind, ref_id)
);
CREATE INDEX ON session_entries (user_id, created_at);
CREATE INDEX ON session_entries (kind, ref_id, created_at) WHERE zone <> 'core';
