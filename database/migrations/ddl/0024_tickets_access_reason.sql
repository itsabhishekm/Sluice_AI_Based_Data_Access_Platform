-- schema: platform
-- The admin assistant had nothing to explain for an access request: reason was always empty. It now holds a plain summary of the current risk report
-- (risk index, band, confidence, the four group scores, floor, suggested action, missing items) and what was requested (months, number of tables).
-- Only stored scores and labels are used, never the researcher's own text, which follows the 30-day rule. The column set is unchanged.
CREATE OR REPLACE VIEW platform.v_tickets AS
SELECT 'access'::text AS ticket_type, r.request_id AS ref_id, r.user_id,
       CASE WHEN r.status IN ('submitted','under_review') THEN 'open'
            WHEN r.status = 'more_info_needed' THEN 'awaiting_user' ELSE 'closed' END AS status,
       CASE rr.band WHEN 'low' THEN 'mild' WHEN 'medium' THEN 'medium' WHEN 'high' THEN 'high' END AS level,
       r.submitted_at AS opened_at, r.decided_at AS closed_at,
       u.full_name AS user_name,
       concat_ws(' ',
         CASE WHEN rr.report_id IS NULL THEN 'No risk report yet.'
              ELSE concat_ws(' ',
                'Risk index ' || round(rr.risk_index, 1) || ' (' || rr.band || ')' || coalesce(', confidence ' || rr.confidence, '') || '.',
                'Scores: ' || nullif(concat_ws(', ', 'consistency ' || round(rr.consistency_score, 2), 'verification ' || round(rr.verification_score, 2),
                                               'exposure ' || round(rr.exposure_score, 2), 'specificity ' || round(rr.specificity_score, 2)), '') || '.',
                CASE WHEN rr.floored THEN 'The risk index was raised to the floor because verification was low.' END,
                'Suggested action: ' || replace(rr.suggested_action, '_', ' ') || '.',
                (SELECT 'Missing: ' || string_agg(DISTINCT m->>'text', '; ') || '.' FROM jsonb_array_elements(rr.flags) m
                 WHERE jsonb_typeof(rr.flags) = 'array' AND m->>'text' IS NOT NULL))
         END,
         'Requested ' || r.access_duration_months || ' month' || CASE WHEN r.access_duration_months = 1 THEN '' ELSE 's' END || ', '
           || (SELECT count(*) FROM request_tables t WHERE t.request_id = r.request_id) || ' table(s).') AS reason,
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
