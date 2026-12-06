-- Keel's own tables. The chat archive is the record everything else can be checked against: nothing edits it,
-- and nothing deletes from it as a side effect (RESTRICT). Knowledge-base tables are made by keel/kb.py.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS project (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9_]{0,31}$'),
    created_at  timestamptz NOT NULL DEFAULT now()
);
-- The project's own description (its purpose file), sent by the hook; the assignment of knowledge tables reads it.
ALTER TABLE project ADD COLUMN IF NOT EXISTS description text NOT NULL DEFAULT '';
ALTER TABLE project ADD COLUMN IF NOT EXISTS described_at timestamptz;
CREATE TABLE IF NOT EXISTS chat (
    id          bigserial PRIMARY KEY,
    project     text NOT NULL REFERENCES project(name) ON DELETE RESTRICT,
    session_id  text NOT NULL,
    turn_index  int  NOT NULL,
    role        text NOT NULL,
    text        text NOT NULL,
    embedding   halfvec(768),
    embed_skip  boolean NOT NULL DEFAULT false,
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('simple', coalesce(text,''))) STORED,
    ts          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (session_id, turn_index)
);
CREATE TABLE IF NOT EXISTS chat_chunk (
    chat_id     bigint NOT NULL REFERENCES chat(id) ON DELETE CASCADE,
    chunk_idx   int NOT NULL,
    embedding   halfvec(768) NOT NULL,
    PRIMARY KEY (chat_id, chunk_idx)
);
CREATE INDEX IF NOT EXISTS chat_unembedded ON chat (id) WHERE embedding IS NULL AND NOT embed_skip;
CREATE INDEX IF NOT EXISTS chat_project_ts_idx ON chat (project, ts DESC);
CREATE INDEX IF NOT EXISTS chat_session_idx ON chat (session_id, turn_index);
CREATE INDEX IF NOT EXISTS chat_session_text_md5 ON chat (session_id, md5(text));
CREATE INDEX IF NOT EXISTS chat_tsv_idx ON chat USING gin (tsv);
CREATE INDEX IF NOT EXISTS chat_hnsw_idx ON chat USING hnsw (embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX IF NOT EXISTS chat_chunk_hnsw_idx ON chat_chunk USING hnsw (embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);
-- THE CHAT ARCHIVE ONLY TAKES NEW ROWS (founder 2026-11-30: "it should be blocked, and not just as a rule, but
-- just physical block"). Postgres itself refuses an UPDATE that changes a stored turn, every DELETE and every
-- TRUNCATE, for every role and every connection, the door's own included. The one UPDATE let through is the
-- drain filling in the search vector (embedding, embed_skip): the turn itself is untouched. Deleting a whole
-- project on the founder's order is scripts/delete_project.sh, which takes the block off inside one transaction.
CREATE OR REPLACE FUNCTION chat_append_only() RETURNS trigger LANGUAGE plpgsql AS $keel$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (NEW.id, NEW.project, NEW.session_id, NEW.turn_index, NEW.role, NEW.text, NEW.ts)
           IS NOT DISTINCT FROM (OLD.id, OLD.project, OLD.session_id, OLD.turn_index, OLD.role, OLD.text, OLD.ts) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'the chat archive only takes new rows: a stored turn is never edited (chat id %)', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RAISE EXCEPTION 'the chat archive only takes new rows: % refused', TG_OP USING ERRCODE = 'insufficient_privilege';
END $keel$;
CREATE OR REPLACE TRIGGER chat_no_edit BEFORE UPDATE OR DELETE ON chat FOR EACH ROW EXECUTE FUNCTION chat_append_only();
CREATE OR REPLACE TRIGGER chat_no_truncate BEFORE TRUNCATE ON chat FOR EACH STATEMENT EXECUTE FUNCTION chat_append_only();
-- The model door: which project a folder is (the door cannot see the disk), and each project's rules and skills
-- as the hooks last sent them (the door matches a prompt against these).
CREATE TABLE IF NOT EXISTS folder (path text PRIMARY KEY, project text NOT NULL);
CREATE TABLE IF NOT EXISTS project_items (project text PRIMARY KEY, items jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
