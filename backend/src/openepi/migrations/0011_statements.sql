-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0011: statements extracted from provisions by a model (E4.3), with their quotes checked by
-- code (E4.4). Each extraction of a version is a run; a new run never edits an earlier one, and
-- readers see the latest finished run. Statements are AI output: origin 'ai_extracted', and
-- every one names the model call that produced it.

CREATE TABLE statement_run (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id           uuid NOT NULL REFERENCES organization(id),
    version_id       uuid NOT NULL REFERENCES document_version(id),
    job_id           uuid REFERENCES job(id),
    prompt           text NOT NULL,
    status           text NOT NULL CHECK (status IN ('complete', 'partial', 'blocked', 'failed')),
    batches          integer NOT NULL CHECK (batches >= 0),
    failed_batches   integer NOT NULL CHECK (failed_batches >= 0),
    statements       integer NOT NULL CHECK (statements >= 0),
    verified         integer NOT NULL CHECK (verified >= 0),
    dropped          integer NOT NULL CHECK (dropped >= 0),
    detail           text CHECK (length(detail) <= 500),
    created_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (verified <= statements)
);
CREATE INDEX statement_run_version ON statement_run (version_id, created_at);

CREATE TABLE statement (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id          uuid NOT NULL REFERENCES organization(id),
    run_id          uuid NOT NULL REFERENCES statement_run(id),
    version_id      uuid NOT NULL REFERENCES document_version(id),
    provision_id    uuid NOT NULL REFERENCES provision(id),
    ordinal         integer NOT NULL CHECK (ordinal >= 0),
    kind            text NOT NULL CHECK (kind IN (
                        'obligation', 'prohibition', 'permission', 'exception', 'responsibility',
                        'approval_requirement', 'definition', 'procedure_step', 'condition', 'other')),
    text            text NOT NULL CHECK (text <> '' AND length(text) <= 1000),
    quote           text NOT NULL,
    quote_verified  boolean NOT NULL,
    char_start      integer,
    char_end        integer,
    modality_cue    text,
    subject         text,
    action          text,
    object          text,
    conditions      jsonb NOT NULL DEFAULT '[]'::jsonb,
    facets          jsonb NOT NULL DEFAULT '{}'::jsonb,
    origin          text NOT NULL DEFAULT 'ai_extracted' CHECK (origin = 'ai_extracted'),
    model_call_id   uuid NOT NULL REFERENCES model_call(id),
    created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- A verified quote has an exact location; an unverified one has none.
    CHECK ((quote_verified AND char_start IS NOT NULL AND char_end > char_start)
           OR (NOT quote_verified AND char_start IS NULL AND char_end IS NULL)),
    UNIQUE (run_id, ordinal)
);
CREATE INDEX statement_version ON statement (version_id, run_id);
CREATE INDEX statement_provision ON statement (provision_id);

CREATE TRIGGER statement_run_no_update
    BEFORE UPDATE ON statement_run
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();
CREATE TRIGGER statement_no_update
    BEFORE UPDATE ON statement
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();

GRANT SELECT, INSERT ON statement_run, statement TO openepi_app;
REVOKE UPDATE, DELETE ON statement_run, statement FROM openepi_app;

ALTER TABLE statement_run ENABLE ROW LEVEL SECURITY;
CREATE POLICY statement_run_visible ON statement_run TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id AND v.org_id = statement_run.org_id));

ALTER TABLE statement ENABLE ROW LEVEL SECURITY;
CREATE POLICY statement_visible ON statement TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id AND v.org_id = statement.org_id));
