-- schema: monitor
ALTER TABLE drift_flags ALTER COLUMN opened_session_id SET NOT NULL;
ALTER TABLE session_positions DROP COLUMN drift_checked_at;
