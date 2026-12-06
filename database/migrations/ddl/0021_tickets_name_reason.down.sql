-- schema: platform
DROP VIEW platform.v_tickets;
CREATE VIEW platform.v_tickets AS
SELECT 'access'::text AS ticket_type, r.request_id AS ref_id, r.user_id,
       CASE WHEN r.status IN ('submitted','under_review') THEN 'open'
            WHEN r.status = 'more_info_needed' THEN 'awaiting_user' ELSE 'closed' END AS status,
       CASE rr.band WHEN 'low' THEN 'mild' WHEN 'medium' THEN 'medium' WHEN 'high' THEN 'high' END AS level,
       r.submitted_at AS opened_at, r.decided_at AS closed_at
FROM access_requests r LEFT JOIN risk_reports rr ON rr.report_id = r.current_report_id
UNION ALL
SELECT 'drift', f.flag_id, f.user_id, f.status, f.level, f.opened_at, f.closed_at FROM drift_flags f
UNION ALL
SELECT 'collusion', f.flag_id, m.user_id, f.status, f.level, f.opened_at, f.closed_at
FROM collusion_flags f JOIN collusion_group_members m USING (group_id)
UNION ALL
SELECT 'appeal', a.appeal_id, r.user_id,
       CASE WHEN a.status IN ('submitted','under_review') THEN 'open' ELSE 'closed' END,
       NULL, a.submitted_at, a.decided_at
FROM request_appeals a JOIN access_requests r USING (request_id);
GRANT SELECT ON platform.v_tickets TO analyzer_ro;
