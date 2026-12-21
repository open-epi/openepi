-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0012: each statement of an extraction run linked to the statement it continues in the
-- previous version of the document (E4.5, 05 §8): unchanged (same_as_previous) or changed
-- (changed_from). Computed by a documented rule (match-1) when the run is stored, so links are
-- deterministic and belong to the run. Reviews are never carried over automatically.

CREATE TABLE statement_link (
    id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id                 uuid NOT NULL REFERENCES organization(id),
    run_id                 uuid NOT NULL REFERENCES statement_run(id),
    version_id             uuid NOT NULL REFERENCES document_version(id),
    statement_id           uuid NOT NULL REFERENCES statement(id),
    previous_statement_id  uuid NOT NULL REFERENCES statement(id),
    type                   text NOT NULL CHECK (type IN ('same_as_previous', 'changed_from')),
    similarity             numeric(4, 3) NOT NULL CHECK (similarity BETWEEN 0 AND 1),
    origin                 text NOT NULL DEFAULT 'deterministic' CHECK (origin = 'deterministic'),
    rule                   text NOT NULL,
    UNIQUE (statement_id),
    UNIQUE (run_id, previous_statement_id)
);
CREATE INDEX statement_link_previous ON statement_link (previous_statement_id);

CREATE TRIGGER statement_link_no_update
    BEFORE UPDATE ON statement_link
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();

GRANT SELECT, INSERT ON statement_link TO openepi_app;
REVOKE UPDATE, DELETE ON statement_link FROM openepi_app;

ALTER TABLE statement_link ENABLE ROW LEVEL SECURITY;
CREATE POLICY statement_link_visible ON statement_link TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id AND v.org_id = statement_link.org_id));
