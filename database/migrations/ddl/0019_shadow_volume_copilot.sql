-- schema: monitor
-- Collusion design 4.2 (volume check) and 14.3 (shadow mode).

-- An approval may carry a pull limit: the most rows a researcher may pull from this table in one footprint window.
-- NULL means no limit, and then the volume check is off for any group that includes this researcher on this table.
ALTER TABLE access.access_grants ADD COLUMN pull_limit_rows bigint CHECK (pull_limit_rows IS NULL OR pull_limit_rows > 0);

-- Footprint ledger: volume_ratio already exists; this says whether the volume check was the reason for the breach.
ALTER TABLE group_footprints ADD COLUMN volume_breach boolean NOT NULL DEFAULT false;

-- Shadow runs: a config version in status 'shadow' is run beside the live one on the same facts. Results are written here with
-- shadow = true, never to collusion_flags, so they cannot appear in the admin queue.
CREATE TABLE collusion_shadow_results (
  result_id      bigserial PRIMARY KEY,
  run_at         timestamptz NOT NULL,
  config_version int NOT NULL REFERENCES collusion_config(version),
  group_id       uuid NOT NULL,
  members        uuid[] NOT NULL,
  shadow         boolean NOT NULL DEFAULT true CHECK (shadow),
  shadow_level   text,
  shadow_rules   text[] NOT NULL DEFAULT '{}',
  live_level     text,
  live_rules     text[] NOT NULL DEFAULT '{}',
  disagrees      boolean NOT NULL,
  detail         jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON collusion_shadow_results (config_version, run_at);
