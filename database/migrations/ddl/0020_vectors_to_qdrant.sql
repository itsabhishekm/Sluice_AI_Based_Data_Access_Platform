-- schema: monitor
-- Embeddings live in Qdrant only. Rejected-request vectors (near-copy check) and session-intent vectors moved out of Postgres.
DROP TABLE rejected_requests;
ALTER TABLE session_intents DROP COLUMN embedding_model;
ALTER TABLE session_intents DROP COLUMN embedding;
