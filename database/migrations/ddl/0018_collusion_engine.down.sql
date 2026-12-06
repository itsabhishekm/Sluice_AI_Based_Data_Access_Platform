-- schema: monitor
ALTER TABLE access.request_answers DROP COLUMN collaborator_emails;
ALTER TABLE collusion_flags DROP COLUMN merged_from;
ALTER TABLE collusion_windows DROP COLUMN extended;
ALTER TABLE collusion_windows DROP COLUMN started_at;
DROP TABLE rejected_requests;
ALTER TABLE reply_terms DROP COLUMN session_id;
