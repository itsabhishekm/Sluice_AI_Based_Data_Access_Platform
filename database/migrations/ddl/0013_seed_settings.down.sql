DELETE FROM platform.platform_settings WHERE key IN
  ('visitor_question_limit','k_small_cohort','query_timeout_seconds','sample_rows_cap','view_max_rows','throttle_factor');
DELETE FROM platform.guardrail_codes WHERE code IN ('prompt_injection','row_request','role_escape','plan_not_allowed','not_select','table_not_granted','column_not_allowed','unsafe_function','pii_in_output');
