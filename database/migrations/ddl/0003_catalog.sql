-- schema: catalog
CREATE TABLE catalog_databases (
  database_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL UNIQUE,            -- genomics, clinical, imaging, public
  description text NOT NULL
);

CREATE TABLE catalog_tables (                  -- a "dataset" on the form is one of these
  table_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  database_id     uuid NOT NULL REFERENCES catalog_databases(database_id),
  name            text NOT NULL,
  description     text NOT NULL,                 -- also embedded for the intent-to-data check
  record_grain    text,                          -- "one row per variant per participant"
  example_questions text[] NOT NULL DEFAULT '{}',-- shown to visitors
  domain_tags     text[] NOT NULL DEFAULT '{}',
  row_estimate    bigint,
  active          boolean NOT NULL DEFAULT true, -- inactive tables show as unavailable
  -- who sees a table: visitors by visitor_visible, researchers by access_grants
  visitor_visible boolean NOT NULL DEFAULT true,
  UNIQUE (database_id, name)
);

CREATE TABLE catalog_columns (                 -- a "cell" in the drift design
  column_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  table_id     uuid NOT NULL REFERENCES catalog_tables(table_id),
  name         text NOT NULL,
  data_type    text NOT NULL,
  description  text NOT NULL,
  tier         smallint NOT NULL CHECK (tier BETWEEN 0 AND 3),
  tier_source  text NOT NULL CHECK (tier_source IN ('profiler','steward')),
  vector_point_id text,                          -- point in the catalog collection
  updated_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (table_id, name)
);

CREATE VIEW column_sensitivity AS               -- the low / moderate / sensitive label the screens show
  SELECT column_id, CASE tier WHEN 3 THEN 'sensitive' WHEN 2 THEN 'moderate' ELSE 'low' END AS sensitivity
  FROM catalog_columns;

CREATE VIEW table_sensitivity AS               -- a table is as sensitive as its most sensitive column
  SELECT table_id, max(tier) AS max_tier,
         CASE max(tier) WHEN 3 THEN 'sensitive' WHEN 2 THEN 'moderate' ELSE 'low' END AS sensitivity
  FROM catalog_columns GROUP BY table_id;

CREATE TABLE topics (                           -- topic ontology, owned by stewards (drift design 3.4)
  topic_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name       text NOT NULL UNIQUE,
  parent_id  uuid REFERENCES topics(topic_id),
  status     text NOT NULL DEFAULT 'active' CHECK (status IN ('active','proposed','retired')),
  created_at timestamptz NOT NULL DEFAULT now()
);
