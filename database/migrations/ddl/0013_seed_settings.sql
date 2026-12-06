-- schema: platform
-- Values stated in the design are seeded. Values the design leaves open are seeded as JSON null,
-- and sluice_database.settings raises NotConfigured until an admin sets them:
--   view_max_rows      open (Part 2 and Part 6 open points)
--   throttle_factor    open
INSERT INTO platform_settings (key, value) VALUES
  ('visitor_question_limit', '15'),
  ('k_small_cohort',         '10'),
  ('query_timeout_seconds',  '30'),
  ('sample_rows_cap',        '10'),
  ('view_max_rows',          'null'),
  ('throttle_factor',        'null')
ON CONFLICT (key) DO NOTHING;

-- Guardrail codes used by packages/guardrails and packages/sql_firewall. The codes are mine (Part 4 lists the sections only).
INSERT INTO guardrail_codes (code, section, check_kind, description) VALUES
  ('prompt_injection',   'input',  'rule', 'The message tries to override instructions or reveal the prompt'),
  ('row_request',        'scope',  'rule', 'A visitor asked for data rows or sample values'),
  ('role_escape',        'scope',  'rule', 'The message asks to act as another role or use a tool outside the role'),
  ('plan_not_allowed',   'planner','rule', 'The plan names a sub agent the role may not use'),
  ('not_select',         'filter', 'rule', 'The SQL is not a single read-only SELECT'),
  ('table_not_granted',  'filter', 'rule', 'The SQL reads a table the user has no grant for'),
  ('column_not_allowed', 'filter', 'rule', 'The SQL reads a column outside the allowed set'),
  ('unsafe_function',    'filter', 'rule', 'The SQL calls a function that is not allowed'),
  ('pii_in_output',      'output', 'rule', 'The answer contains values that look like personal data or data rows')
ON CONFLICT (code) DO NOTHING;
