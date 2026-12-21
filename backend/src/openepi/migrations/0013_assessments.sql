-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0013: assessments (05 §5, §10; E5.6). An assessment is one question or situation, asked by
-- one principal, answered by a job. Its findings are AI interpretation with verified evidence;
-- the outcome is computed by code. The record keeps the candidate provisions and the corpus
-- snapshot, so the same inputs can be run again. Only the person who asked, and
-- administrators, can read it: the answer quotes sources that others may not see.

CREATE TABLE assessment (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id           uuid NOT NULL REFERENCES organization(id),
    principal_id     uuid NOT NULL REFERENCES principal(id),
    job_id           uuid REFERENCES job(id),
    question         text NOT NULL CHECK (question <> '' AND length(question) <= 2000),
    situation        text CHECK (length(situation) <= 8000),
    as_of            date NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX assessment_principal ON assessment (org_id, principal_id, created_at);

-- The result, written once when the job finishes.
CREATE TABLE assessment_result (
    assessment_id    uuid PRIMARY KEY REFERENCES assessment(id),
    org_id           uuid NOT NULL REFERENCES organization(id),
    status           text NOT NULL CHECK (status IN ('done', 'failed')),
    outcome          text CHECK (outcome IN ('supported', 'conditional', 'potentially_inconsistent',
                                             'conflicting_requirements', 'insufficient_information',
                                             'human_review_required')),
    envelope         jsonb,
    error            text CHECK (length(error) <= 500),
    candidates       uuid[] NOT NULL DEFAULT '{}',   -- provisions placed in the model's context
    corpus_snapshot  jsonb NOT NULL DEFAULT '{}'::jsonb,
    prompt           text,
    model_call_ids   uuid[] NOT NULL DEFAULT '{}',
    completed_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((status = 'done') = (outcome IS NOT NULL AND envelope IS NOT NULL))
);

CREATE TABLE finding (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id           uuid NOT NULL REFERENCES organization(id),
    assessment_id    uuid NOT NULL REFERENCES assessment(id),
    ordinal          integer NOT NULL CHECK (ordinal >= 0),
    kind             text NOT NULL CHECK (kind IN ('applicable_requirement')),
    applicability    text NOT NULL CHECK (applicability IN ('applies', 'applies_if', 'does_not_apply',
                                                            'cannot_determine')),
    statement_kind   text NOT NULL,
    text             text NOT NULL CHECK (length(text) <= 1000),
    responsible_actor text,
    conditions       jsonb NOT NULL DEFAULT '[]'::jsonb,
    missing_facts    jsonb NOT NULL DEFAULT '[]'::jsonb,
    provision_id     uuid NOT NULL REFERENCES provision(id),
    version_id       uuid NOT NULL REFERENCES document_version(id),
    quote            text NOT NULL,
    char_start       integer NOT NULL,
    char_end         integer NOT NULL,
    origin           text NOT NULL DEFAULT 'ai_interpretation' CHECK (origin = 'ai_interpretation'),
    review_state     text NOT NULL DEFAULT 'unreviewed' CHECK (review_state = 'unreviewed'),
    model_call_id    uuid NOT NULL REFERENCES model_call(id),
    CHECK (char_end > char_start),
    UNIQUE (assessment_id, ordinal)
);

CREATE TRIGGER assessment_no_update BEFORE UPDATE ON assessment
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();
CREATE TRIGGER assessment_result_no_update BEFORE UPDATE ON assessment_result
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();
CREATE TRIGGER finding_no_update BEFORE UPDATE ON finding
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();

GRANT SELECT, INSERT ON assessment, assessment_result, finding TO openepi_app;
REVOKE UPDATE, DELETE ON assessment, assessment_result, finding FROM openepi_app;

-- The asker and administrators of the organization.
CREATE FUNCTION openepi_can_see_assessment(org uuid, asker uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT org = nullif(current_setting('openepi.org_id', true), '')::uuid
       AND (coalesce(current_setting('openepi.admin', true), '') = 'on'
            OR asker = nullif(current_setting('openepi.principal_id', true), '')::uuid)
$$;

ALTER TABLE assessment ENABLE ROW LEVEL SECURITY;
CREATE POLICY assessment_visible ON assessment TO openepi_app
    USING (openepi_can_see_assessment(org_id, principal_id))
    WITH CHECK (org_id = nullif(current_setting('openepi.org_id', true), '')::uuid
                AND principal_id = nullif(current_setting('openepi.principal_id', true), '')::uuid);

ALTER TABLE assessment_result ENABLE ROW LEVEL SECURITY;
CREATE POLICY assessment_result_visible ON assessment_result TO openepi_app
    USING (EXISTS (SELECT 1 FROM assessment a WHERE a.id = assessment_id));

ALTER TABLE finding ENABLE ROW LEVEL SECURITY;
CREATE POLICY finding_visible ON finding TO openepi_app
    USING (EXISTS (SELECT 1 FROM assessment a WHERE a.id = assessment_id));
