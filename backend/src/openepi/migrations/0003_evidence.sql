-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0003: evidence. A verifiable pointer into a document version: an exact character span of
-- its canonical text, the quote found there, and the hashes needed to check both later.

CREATE TABLE evidence (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id            uuid NOT NULL REFERENCES organization(id),
    version_id        uuid NOT NULL REFERENCES document_version(id),
    provision_id      uuid REFERENCES provision(id),  -- innermost provision containing the span
    char_start        integer NOT NULL CHECK (char_start >= 0),
    char_end          integer NOT NULL,
    quote             text NOT NULL,
    quote_sha256      text NOT NULL CHECK (quote_sha256 ~ '^[0-9a-f]{64}$'),      -- of the normalized quote
    version_sha256    text NOT NULL CHECK (version_sha256 ~ '^[0-9a-f]{64}$'),    -- the source file's hash
    canonical_sha256  text NOT NULL CHECK (canonical_sha256 ~ '^[0-9a-f]{64}$'),  -- the canonical text's hash
    actor_type        text NOT NULL CHECK (actor_type IN ('user', 'ai', 'system')),
    actor_id          text NOT NULL CHECK (actor_id <> ''),
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (char_end > char_start),
    CHECK (char_end - char_start <= 20000),
    UNIQUE (version_id, char_start, char_end)
);

CREATE INDEX evidence_version ON evidence (version_id, char_start);

-- On insert the database itself checks that the quote is exactly the text at the span and
-- that the recorded hashes are the version's, so no evidence row can ever point at words
-- the document does not contain.
CREATE FUNCTION evidence_check_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v record;
BEGIN
    SELECT org_id, sha256, canonical_text, canonical_sha256 INTO v
    FROM document_version WHERE id = NEW.version_id;
    IF v.canonical_text IS NULL THEN
        RAISE EXCEPTION 'document version % has no parsed text', NEW.version_id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.org_id <> v.org_id THEN
        RAISE EXCEPTION 'evidence organization does not match the version'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.char_end > char_length(v.canonical_text)
       OR substr(v.canonical_text, NEW.char_start + 1, NEW.char_end - NEW.char_start) <> NEW.quote THEN
        RAISE EXCEPTION 'evidence quote does not match the text at %..%', NEW.char_start, NEW.char_end
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.version_sha256 <> v.sha256 OR NEW.canonical_sha256 <> v.canonical_sha256 THEN
        RAISE EXCEPTION 'evidence hashes do not match the version'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.provision_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM provision p WHERE p.id = NEW.provision_id AND p.version_id = NEW.version_id
          AND p.char_start <= NEW.char_start AND p.char_end >= NEW.char_end) THEN
        RAISE EXCEPTION 'evidence provision does not contain the span'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER evidence_check_insert
    BEFORE INSERT ON evidence
    FOR EACH ROW EXECUTE FUNCTION evidence_check_insert();

CREATE FUNCTION evidence_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'evidence is immutable (% refused)', TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE TRIGGER evidence_immutable
    BEFORE UPDATE OR DELETE ON evidence
    FOR EACH ROW EXECUTE FUNCTION evidence_immutable();
