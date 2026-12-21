-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0009: text in a document that looks like an instruction to an AI system (prompt injection),
-- found by deterministic heuristics at ingestion (threat model 07 §5). A flag is a warning for
-- people and downstream agents; the text itself is never changed. Derived rows, like 0008.

CREATE TABLE injection_flag (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        uuid NOT NULL REFERENCES organization(id),
    version_id    uuid NOT NULL REFERENCES document_version(id),
    provision_id  uuid NOT NULL REFERENCES provision(id),
    rule          text NOT NULL CHECK (rule IN ('instruction_override', 'ai_addressed', 'role_marker',
                                                'prompt_reference', 'hidden_characters')),
    char_start    integer NOT NULL CHECK (char_start >= 0),
    char_end      integer NOT NULL,
    excerpt       text NOT NULL CHECK (length(excerpt) <= 200),
    extractor     text NOT NULL,
    CHECK (char_end > char_start)
);
CREATE INDEX injection_flag_version ON injection_flag (version_id, char_start);
CREATE INDEX injection_flag_provision ON injection_flag (provision_id);

CREATE TRIGGER injection_flag_no_update
    BEFORE UPDATE ON injection_flag
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();

GRANT SELECT, INSERT, UPDATE, DELETE ON injection_flag TO openepi_app;

ALTER TABLE injection_flag ENABLE ROW LEVEL SECURITY;
CREATE POLICY injection_flag_visible ON injection_flag TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id AND v.org_id = injection_flag.org_id));
