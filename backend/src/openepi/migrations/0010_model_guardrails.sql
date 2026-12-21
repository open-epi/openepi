-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0010: guardrails around model calls (E4.1, ADR 0008 and 0012).
--   * Each source says which models may read its text: any configured model, only a model the
--     operator declared self-hosted, or none at all.
--   * Every model call, and every call the guardrails refused, is logged in model_call. The log
--     holds identifiers, hashes and counts, never prompt or document text. It is append-only.
--   * openepi_model_usage() sums an organization's usage for the budget guard, whoever asks.

ALTER TABLE source
    ADD COLUMN model_use text NOT NULL DEFAULT 'any' CHECK (model_use IN ('any', 'self_hosted', 'none'));

CREATE TABLE model_call (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id           uuid NOT NULL REFERENCES organization(id),
    occurred_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id         text NOT NULL CHECK (actor_id <> ''),
    job_id           uuid REFERENCES job(id),
    prompt           text NOT NULL CHECK (prompt ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+@[1-9][0-9]*$'),
    prompt_sha256    text NOT NULL CHECK (prompt_sha256 ~ '^[0-9a-f]{64}$'),
    attempt          integer NOT NULL DEFAULT 1 CHECK (attempt BETWEEN 1 AND 5),
    provider         text NOT NULL,
    external         boolean NOT NULL,
    model_requested  text NOT NULL,
    model            text,          -- the model that answered; may differ after a refusal fallback
    source_ids       uuid[] NOT NULL DEFAULT '{}',
    input_refs       text[] NOT NULL DEFAULT '{}',
    input_tokens     integer CHECK (input_tokens >= 0),
    output_tokens    integer CHECK (output_tokens >= 0),
    cost_estimate    numeric(14, 6) CHECK (cost_estimate >= 0),
    latency_ms       integer CHECK (latency_ms >= 0),
    outcome          text NOT NULL CHECK (outcome IN (
                         'ok', 'invalid_output', 'refused', 'truncated', 'error',
                         'blocked_by_source', 'blocked_by_budget')),
    detail           text CHECK (length(detail) <= 500)
);
CREATE INDEX model_call_time ON model_call (org_id, occurred_at);
CREATE INDEX model_call_job ON model_call (job_id) WHERE job_id IS NOT NULL;

CREATE FUNCTION model_call_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'model_call is append-only (% refused)', TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE TRIGGER model_call_no_update_delete
    BEFORE UPDATE OR DELETE ON model_call
    FOR EACH ROW EXECUTE FUNCTION model_call_append_only();

CREATE TRIGGER model_call_no_truncate
    BEFORE TRUNCATE ON model_call
    FOR EACH STATEMENT EXECUTE FUNCTION model_call_append_only();

GRANT SELECT, INSERT ON model_call TO openepi_app;
REVOKE UPDATE, DELETE ON model_call FROM openepi_app;

-- Administrators read the log; anyone acting in the organization may add to it.
ALTER TABLE model_call ENABLE ROW LEVEL SECURITY;
CREATE POLICY model_call_read ON model_call FOR SELECT TO openepi_app
    USING (org_id = nullif(current_setting('openepi.org_id', true), '')::uuid
           AND coalesce(current_setting('openepi.admin', true), '') = 'on');
CREATE POLICY model_call_write ON model_call FOR INSERT TO openepi_app
    WITH CHECK (org_id = nullif(current_setting('openepi.org_id', true), '')::uuid);

-- Usage of one organization since a moment, for the budget guard. It runs with its owner's
-- rights so that a caller who may not read the log is still counted. The application role may
-- ask only about the organization it is acting for; it learns totals, never rows.
CREATE FUNCTION openepi_model_usage(org uuid, since timestamptz)
RETURNS TABLE (calls bigint, input_tokens bigint, output_tokens bigint, cost numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
    IF current_setting('role', true) = 'openepi_app'
       AND org IS DISTINCT FROM nullif(current_setting('openepi.org_id', true), '')::uuid THEN
        RAISE EXCEPTION 'usage of another organization refused' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY
        SELECT count(*) FILTER (WHERE m.outcome NOT IN ('blocked_by_source', 'blocked_by_budget')),
               coalesce(sum(m.input_tokens), 0)::bigint,
               coalesce(sum(m.output_tokens), 0)::bigint,
               coalesce(sum(m.cost_estimate), 0)
        FROM model_call m
        WHERE m.org_id = org AND m.occurred_at >= since;
END;
$$;
REVOKE ALL ON FUNCTION openepi_model_usage(uuid, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION openepi_model_usage(uuid, timestamptz) TO openepi_app;
