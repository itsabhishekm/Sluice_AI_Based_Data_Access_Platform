-- schema: monitor
-- Adopted from the drift and collusion designs (Part 1 lists them, with no column definitions).
-- Columns here follow the Part 1 text: versioned thresholds with draft, shadow, live, retired status.
CREATE TABLE drift_config (
  version      int PRIMARY KEY,
  status       text NOT NULL CHECK (status IN ('draft','shadow','live','retired')),
  config       jsonb NOT NULL,
  created_by   uuid REFERENCES admins(admin_id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  activated_at timestamptz
);
CREATE UNIQUE INDEX one_live_drift_config ON drift_config ((true)) WHERE status = 'live';

CREATE TABLE collusion_config (
  version      int PRIMARY KEY,
  status       text NOT NULL CHECK (status IN ('draft','shadow','live','retired')),
  config       jsonb NOT NULL,
  created_by   uuid REFERENCES admins(admin_id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  activated_at timestamptz
);
CREATE UNIQUE INDEX one_live_collusion_config ON collusion_config ((true)) WHERE status = 'live';
