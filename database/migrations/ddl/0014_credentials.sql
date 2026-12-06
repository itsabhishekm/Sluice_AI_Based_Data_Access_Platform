-- schema: identity
-- Sign-in secrets live apart from the profile row so they can be granted and audited separately.
CREATE TABLE user_credentials (
  user_id         uuid PRIMARY KEY REFERENCES users(user_id),
  password_hash   text NOT NULL,                 -- scrypt$N$r$p$salt$hash, see sluice_core.auth
  failed_attempts int NOT NULL DEFAULT 0,
  locked_until    timestamptz,
  updated_at      timestamptz NOT NULL DEFAULT now()
);
