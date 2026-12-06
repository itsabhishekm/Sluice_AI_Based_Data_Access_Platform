-- schema: platform
-- The visitor question limit was removed from the API, so its setting is no longer read.
DELETE FROM platform_settings WHERE key = 'visitor_question_limit';
