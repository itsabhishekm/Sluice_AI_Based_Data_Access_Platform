-- schema: monitor
-- Embedding of a session's intent summary, used by collusion rule C1. Stored inline (no pgvector dependency):
-- the groups are small, so the comparison runs in the detector, not in the database.
ALTER TABLE session_intents ADD COLUMN embedding double precision[];
ALTER TABLE session_intents ADD COLUMN embedding_model text;
