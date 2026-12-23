-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0014: human review (05 §3; E8.1 to E8.3). A review is a person's judgement on a statement or
-- an assessment finding. Reviews are append-only: the reviewed record never changes, and its
-- current review state is the latest verdict that is not a comment. An amendment keeps the
-- person's corrected wording on the review itself (origin human_authored by construction).
-- decision_authority marks the only path to "the organization decided"; code allows it only for
-- a policy owner who can see the source.

CREATE TABLE review (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id             uuid NOT NULL REFERENCES organization(id),
    subject_kind       text NOT NULL CHECK (subject_kind IN ('statement', 'finding')),
    subject_id         uuid NOT NULL,
    reviewer_id        uuid NOT NULL REFERENCES principal(id),
    reviewer           text NOT NULL CHECK (reviewer <> ''),   -- kind:handle when reviewed
    verdict            text NOT NULL CHECK (verdict IN ('confirmed', 'rejected', 'amended',
                                                        'needs_policy_owner', 'comment')),
    comment            text CHECK (length(comment) <= 4000),
    amended_text       text CHECK (length(amended_text) <= 4000),
    decision_authority boolean NOT NULL DEFAULT false,
    created_at         timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((verdict = 'amended') = (amended_text IS NOT NULL AND amended_text <> '')),
    CHECK (verdict <> 'comment' OR (comment IS NOT NULL AND comment <> '')),
    CHECK (NOT decision_authority OR verdict IN ('confirmed', 'rejected', 'amended'))
);
CREATE INDEX review_subject ON review (org_id, subject_kind, subject_id, created_at);
CREATE INDEX review_reviewer ON review (org_id, reviewer_id, created_at);

CREATE FUNCTION review_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'reviews are append-only and cannot be changed or removed'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;
CREATE TRIGGER review_no_change BEFORE UPDATE OR DELETE ON review
    FOR EACH ROW EXECUTE FUNCTION review_append_only();
CREATE TRIGGER review_no_truncate BEFORE TRUNCATE ON review
    FOR EACH STATEMENT EXECUTE FUNCTION review_append_only();

GRANT SELECT, INSERT ON review TO openepi_app;
REVOKE UPDATE, DELETE, TRUNCATE ON review FROM openepi_app;

-- A review is visible to whoever can see what it reviews (row security on statement and finding
-- applies inside these subqueries), and can be written only in one's own name.
CREATE FUNCTION openepi_can_see_subject(p_kind text, p_subject uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT CASE p_kind
        WHEN 'statement' THEN EXISTS (SELECT 1 FROM statement s WHERE s.id = p_subject)
        WHEN 'finding' THEN EXISTS (SELECT 1 FROM finding f WHERE f.id = p_subject)
        ELSE false END
$$;

ALTER TABLE review ENABLE ROW LEVEL SECURITY;
CREATE POLICY review_visible ON review TO openepi_app
    USING (org_id = nullif(current_setting('openepi.org_id', true), '')::uuid
           AND openepi_can_see_subject(subject_kind, subject_id))
    WITH CHECK (org_id = nullif(current_setting('openepi.org_id', true), '')::uuid
                AND reviewer_id = nullif(current_setting('openepi.principal_id', true), '')::uuid
                AND openepi_can_see_subject(subject_kind, subject_id));
