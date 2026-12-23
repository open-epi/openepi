-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0017: relationships between provisions inferred by a model (E6.3): one provision implements,
-- makes an exception to, or assigns responsibility for another. Every link carries an exact
-- quote from each side, both checked by code, and names the model call that proposed it
-- (origin 'ai_inferred'). Each inference over a version is a run; runs never change. A link is
-- visible only to someone who can see both of its provisions. Links can be reviewed.
-- (Deterministic references stay in text_reference, resolved when read; see 05 §11.)

CREATE TABLE relationship_run (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id           uuid NOT NULL REFERENCES organization(id),
    version_id       uuid NOT NULL REFERENCES document_version(id),
    job_id           uuid REFERENCES job(id),
    prompt           text NOT NULL,
    status           text NOT NULL CHECK (status IN ('complete', 'partial', 'blocked', 'failed')),
    calls            integer NOT NULL CHECK (calls >= 0),
    failed_calls     integer NOT NULL CHECK (failed_calls >= 0),
    links            integer NOT NULL CHECK (links >= 0),
    dropped          integer NOT NULL CHECK (dropped >= 0),
    detail           text CHECK (length(detail) <= 500),
    created_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX relationship_run_version ON relationship_run (version_id, created_at);

CREATE TABLE relationship (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id             uuid NOT NULL REFERENCES organization(id),
    run_id             uuid NOT NULL REFERENCES relationship_run(id),
    type               text NOT NULL CHECK (type IN ('implements', 'exception_to', 'assigns_responsibility')),
    from_provision_id  uuid NOT NULL REFERENCES provision(id),
    from_version_id    uuid NOT NULL REFERENCES document_version(id),
    from_quote         text NOT NULL CHECK (from_quote <> ''),
    from_start         integer NOT NULL,
    from_end           integer NOT NULL,
    to_provision_id    uuid NOT NULL REFERENCES provision(id),
    to_version_id      uuid NOT NULL REFERENCES document_version(id),
    to_quote           text NOT NULL CHECK (to_quote <> ''),
    to_start           integer NOT NULL,
    to_end             integer NOT NULL,
    rationale          text NOT NULL CHECK (rationale <> '' AND length(rationale) <= 1000),
    origin             text NOT NULL DEFAULT 'ai_inferred' CHECK (origin = 'ai_inferred'),
    model_call_id      uuid NOT NULL REFERENCES model_call(id),
    created_at         timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (from_end > from_start AND to_end > to_start),
    CHECK (from_provision_id <> to_provision_id),
    UNIQUE (run_id, type, from_provision_id, to_provision_id)
);
CREATE INDEX relationship_from ON relationship (from_provision_id, type);
CREATE INDEX relationship_to ON relationship (to_provision_id, type);
CREATE INDEX relationship_run_links ON relationship (run_id);

CREATE TRIGGER relationship_run_no_update
    BEFORE UPDATE ON relationship_run
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();
CREATE TRIGGER relationship_no_update
    BEFORE UPDATE ON relationship
    FOR EACH ROW EXECUTE FUNCTION derived_row_no_update();

GRANT SELECT, INSERT ON relationship_run, relationship TO openepi_app;
REVOKE UPDATE, DELETE ON relationship_run, relationship FROM openepi_app;

ALTER TABLE relationship_run ENABLE ROW LEVEL SECURITY;
CREATE POLICY relationship_run_visible ON relationship_run TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id
                   AND v.org_id = relationship_run.org_id));

-- Both ends: the provision policy hides provisions of sources outside the caller's groups.
ALTER TABLE relationship ENABLE ROW LEVEL SECURITY;
CREATE POLICY relationship_visible ON relationship TO openepi_app
    USING (EXISTS (SELECT 1 FROM provision p WHERE p.id = from_provision_id)
           AND EXISTS (SELECT 1 FROM provision p WHERE p.id = to_provision_id));

-- Relationships can be reviewed like statements and findings.
ALTER TABLE review DROP CONSTRAINT review_subject_kind_check;
ALTER TABLE review ADD CONSTRAINT review_subject_kind_check
    CHECK (subject_kind IN ('statement', 'finding', 'relationship'));

CREATE OR REPLACE FUNCTION openepi_can_see_subject(p_kind text, p_subject uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT CASE p_kind
        WHEN 'statement' THEN EXISTS (SELECT 1 FROM statement s WHERE s.id = p_subject)
        WHEN 'finding' THEN EXISTS (SELECT 1 FROM finding f WHERE f.id = p_subject)
        WHEN 'relationship' THEN EXISTS (SELECT 1 FROM relationship r WHERE r.id = p_subject)
        ELSE false END
$$;
