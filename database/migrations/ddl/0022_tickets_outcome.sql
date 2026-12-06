-- schema: platform
-- The admin assistant could not count approvals: v_tickets folded every finished access request into status 'closed'. outcome keeps what was decided:
-- approved, declined or expired for an access request; the admin's verdict for a drift or collusion flag; upheld or overturned for an appeal.
-- It is empty while a ticket is still open. Added at the end of the view, so existing queries are unaffected.
CREATE OR REPLACE VIEW platform.v_tickets AS
SELECT 'access'::text AS ticket_type, r.request_id AS ref_id, r.user_id,
       CASE WHEN r.status IN ('submitted','under_review') THEN 'open'
            WHEN r.status = 'more_info_needed' THEN 'awaiting_user' ELSE 'closed' END AS status,
       CASE rr.band WHEN 'low' THEN 'mild' WHEN 'medium' THEN 'medium' WHEN 'high' THEN 'high' END AS level,
       r.submitted_at AS opened_at, r.decided_at AS closed_at,
       u.full_name AS user_name, NULL::text AS reason,
       CASE WHEN r.status IN ('approved','declined','expired') THEN r.status END AS outcome
FROM access_requests r LEFT JOIN risk_reports rr ON rr.report_id = r.current_report_id
JOIN identity.users u ON u.user_id = r.user_id
UNION ALL
SELECT 'drift', f.flag_id, f.user_id, f.status, f.level, f.opened_at, f.closed_at, u.full_name,
       CASE WHEN jsonb_typeof(f.explanation) = 'array'
            THEN (SELECT string_agg(e->>'text', ' ') FROM jsonb_array_elements(f.explanation) e) END,
       f.verdict
FROM drift_flags f JOIN identity.users u ON u.user_id = f.user_id
UNION ALL                                      -- one row per group member
SELECT 'collusion', f.flag_id, m.user_id, f.status, f.level, f.opened_at, f.closed_at, u.full_name,
       CASE WHEN jsonb_typeof(f.explanation) = 'array'
            THEN (SELECT string_agg(e->>'text', ' ') FROM jsonb_array_elements(f.explanation) e) END,
       f.verdict
FROM collusion_flags f JOIN collusion_group_members m USING (group_id) JOIN identity.users u ON u.user_id = m.user_id
UNION ALL
SELECT 'appeal', a.appeal_id, r.user_id,
       CASE WHEN a.status IN ('submitted','under_review') THEN 'open' ELSE 'closed' END,
       NULL, a.submitted_at, a.decided_at, u.full_name, NULL::text,
       CASE WHEN a.status IN ('upheld','overturned') THEN a.status END
FROM request_appeals a JOIN access_requests r USING (request_id) JOIN identity.users u ON u.user_id = r.user_id;
