-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0006: explicit cross-references and supersession notices found in canonical text
-- (deterministic origin). Mentions are stored as found; which document, version and
-- provision they point to is resolved when read, so documents ingested or superseded later
-- are taken into account without re-extraction, and nothing is resolved to a document the
-- reader may not see.

-- Comparable form of an instrument title: lower case, leading "the" dropped, punctuation and
-- runs of spaces collapsed to one space. Used on both sides of every comparison.
CREATE FUNCTION openepi_title_key(t text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE RETURNS NULL ON NULL INPUT AS $$
    SELECT nullif(btrim(regexp_replace(regexp_replace(lower(t), '^\s*the\s+', ''),
                                       '[^[:alnum:]]+', ' ', 'g')), '')
$$;

CREATE INDEX document_title_key ON document (org_id, openepi_title_key(title));

CREATE TABLE text_reference (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        uuid NOT NULL REFERENCES organization(id),
    version_id    uuid NOT NULL REFERENCES document_version(id),
    provision_id  uuid NOT NULL REFERENCES provision(id),
    kind          text NOT NULL CHECK (kind IN ('references', 'supersedes')),
    char_start    integer NOT NULL CHECK (char_start >= 0),
    char_end      integer NOT NULL,
    mention       text NOT NULL CHECK (mention <> ''),
    target_title  text CHECK (target_title <> ''),
    target_label  text CHECK (target_label <> ''),
    extractor     text NOT NULL,
    CHECK (char_end > char_start),
    CHECK (target_title IS NOT NULL OR target_label IS NOT NULL),
    CHECK (kind = 'references' OR target_title IS NOT NULL)
);

CREATE INDEX text_reference_version ON text_reference (version_id, char_start);
CREATE INDEX text_reference_target ON text_reference (org_id, openepi_title_key(target_title));

-- Which versions have been scanned, and by which extractor version (for backfills).
CREATE TABLE reference_extraction (
    version_id  uuid PRIMARY KEY REFERENCES document_version(id),
    org_id      uuid NOT NULL REFERENCES organization(id),
    extractor   text NOT NULL,
    mentions    integer NOT NULL CHECK (mentions >= 0),
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Mentions are derived from immutable text: never edited. A newer extractor replaces a
-- version's mentions as a whole (delete, then insert).
CREATE FUNCTION text_reference_no_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'text references cannot be edited'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE TRIGGER text_reference_no_update
    BEFORE UPDATE ON text_reference
    FOR EACH ROW EXECUTE FUNCTION text_reference_no_update();

GRANT SELECT, INSERT, UPDATE, DELETE ON text_reference, reference_extraction TO openepi_app;

ALTER TABLE text_reference ENABLE ROW LEVEL SECURITY;
CREATE POLICY text_reference_visible ON text_reference TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id AND v.org_id = text_reference.org_id));

ALTER TABLE reference_extraction ENABLE ROW LEVEL SECURITY;
CREATE POLICY reference_extraction_visible ON reference_extraction TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id));
