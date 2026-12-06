-- schema: identity
CREATE TABLE users (
  user_id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  platform_role     text NOT NULL CHECK (platform_role IN ('researcher','admin')),
  email             citext NOT NULL UNIQUE,
  full_name         text NOT NULL,
  phone             text,
  email_verified_at timestamptz,
  phone_verified_at timestamptz,
  person_role       text CHECK (person_role IN ('student','postdoc','faculty','industry','independent')),
  affiliation_org   text,
  affiliation_dept  text,
  orcid             text,
  profile_url       text,
  account_status    text NOT NULL DEFAULT 'pending'
                    CHECK (account_status IN ('pending','active','suspended','closed')),
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE admins (
  admin_id    uuid PRIMARY KEY REFERENCES users(user_id),
  admin_role  text NOT NULL CHECK (admin_role IN ('reviewer','steward','owner')),
  permissions text[] NOT NULL DEFAULT '{}',   -- 'audit' lets the admin reveal relay terms; owner only by default
  active      boolean NOT NULL DEFAULT true,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE teams (
  team_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,
  created_by  uuid NOT NULL REFERENCES users(user_id),
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE team_members (
  team_id      uuid REFERENCES teams(team_id),
  member_email citext NOT NULL,
  member_name  text NOT NULL,
  user_id      uuid REFERENCES users(user_id),      -- null until they join
  status       text NOT NULL CHECK (status IN ('invited','joined')),
  invited_at   timestamptz NOT NULL DEFAULT now(),
  joined_at    timestamptz,
  PRIMARY KEY (team_id, member_email)
);
