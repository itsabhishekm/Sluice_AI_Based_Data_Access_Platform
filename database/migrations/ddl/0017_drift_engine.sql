-- schema: monitor
-- A flag opened by a view change (rule R7, or R4 in a window) has no session behind it.
ALTER TABLE drift_flags ALTER COLUMN opened_session_id DROP NOT NULL;
-- Set once the rule engine has judged the session, so a retried event never counts a session twice in a window.
ALTER TABLE session_positions ADD COLUMN drift_checked_at timestamptz;
