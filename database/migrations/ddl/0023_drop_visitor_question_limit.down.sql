INSERT INTO platform.platform_settings (key, value) VALUES ('visitor_question_limit', '15') ON CONFLICT (key) DO NOTHING;
