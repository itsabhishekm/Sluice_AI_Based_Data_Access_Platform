-- schema: workspace
CREATE TABLE views (
  view_id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES users(user_id),
  profile_id      uuid NOT NULL REFERENCES user_profiles(profile_id),  -- profile the view was first built under
  name            text NOT NULL,
  status          text NOT NULL CHECK (status IN ('draft','building','ready','failed','suspended','retired')),   -- ready replaces confirmed; suspended when a grant lapses
  current_version int  NOT NULL DEFAULT 1,
  confirmed_at    timestamptz,
  retired_at      timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, name)
);

CREATE TABLE view_versions (
  view_id     uuid REFERENCES views(view_id),
  version     int  NOT NULL,
  definition  jsonb NOT NULL,           -- canonical: tables, columns, sorted filter predicates, joins, group by, row limit
  def_hash    text NOT NULL,
  row_limit   int  NOT NULL,
  est_rows    bigint,
  reason      text,                     -- the reason given for the change
  saved_by    uuid NOT NULL REFERENCES users(user_id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (view_id, version)
);
CREATE INDEX ON view_versions (view_id, def_hash);

CREATE TABLE view_version_columns (
  view_id       uuid NOT NULL,
  version       int  NOT NULL,
  column_id     uuid NOT NULL REFERENCES catalog_columns(column_id),
  justification text,                   -- required when the column tier is 2 or 3
  PRIMARY KEY (view_id, version, column_id),
  FOREIGN KEY (view_id, version) REFERENCES view_versions(view_id, version)
);
CREATE INDEX ON view_version_columns (column_id);

CREATE TABLE api_keys (
  key_id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  view_id      uuid NOT NULL REFERENCES views(view_id),
  user_id      uuid NOT NULL REFERENCES users(user_id),
  key_prefix   text NOT NULL,           -- first characters, shown in the UI
  key_hash     text NOT NULL,           -- only the hash is stored
  scopes       text[] NOT NULL DEFAULT '{read}',
  status       text NOT NULL CHECK (status IN ('active','revoked')),
  created_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz,
  last_used_at timestamptz,
  revoked_at   timestamptz, revoked_by uuid REFERENCES users(user_id)
);
CREATE UNIQUE INDEX one_active_key ON api_keys (view_id) WHERE status = 'active';
