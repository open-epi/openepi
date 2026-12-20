-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0008: defined terms and dated statements found in canonical text (deterministic origin).
-- Like text_reference, rows are derived from immutable text: never edited, replaced as a
-- whole when a newer extractor rescans a version. reference_extraction now records the
-- combined version of all deterministic extractors that scanned a version.

CREATE TABLE defined_term (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        uuid NOT NULL REFERENCES organization(id),
    version_id    uuid NOT NULL REFERENCES document_version(id),
    provision_id  uuid NOT NULL REFERENCES provision(id),
    term          text NOT NULL CHECK (term <> '' AND length(term) <= 80),
    char_start    integer NOT NULL CHECK (char_start >= 0),
    char_end      integer NOT NULL,
    definition    text NOT NULL,
    rule          text NOT NULL CHECK (rule IN ('quoted_means', 'definitions_list', 'alias')),
    extractor     text NOT NULL,
    CHECK (char_end > char_start)
);
CREATE INDEX defined_term_version ON defined_term (version_id, char_start);
CREATE INDEX defined_term_lookup ON defined_term (org_id, lower(term));

CREATE TABLE dated_statement (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        uuid NOT NULL REFERENCES organization(id),
    version_id    uuid NOT NULL REFERENCES document_version(id),
    provision_id  uuid NOT NULL REFERENCES provision(id),
    role          text NOT NULL CHECK (role IN ('effective', 'approved', 'review')),
    value         date NOT NULL,
    char_start    integer NOT NULL CHECK (char_start >= 0),
    char_end      integer NOT NULL,
    sentence      text NOT NULL,
    extractor     text NOT NULL,
    CHECK (char_end > char_start)
);
CREATE INDEX dated_statement_version ON dated_statement (version_id, char_start);

CREATE FUNCTION derived_row_no_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are derived from immutable text and cannot be edited', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE TRIGGER defined_term_no_update
    BEFORE UPDATE ON defined_term
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();
CREATE TRIGGER dated_statement_no_update
    BEFORE UPDATE ON dated_statement
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();

GRANT SELECT, INSERT, UPDATE, DELETE ON defined_term, dated_statement TO openepi_app;

ALTER TABLE defined_term ENABLE ROW LEVEL SECURITY;
CREATE POLICY defined_term_visible ON defined_term TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id AND v.org_id = defined_term.org_id));

ALTER TABLE dated_statement ENABLE ROW LEVEL SECURITY;
CREATE POLICY dated_statement_visible ON dated_statement TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id AND v.org_id = dated_statement.org_id));
