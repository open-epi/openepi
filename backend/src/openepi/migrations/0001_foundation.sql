-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0001: organizations, principals and access groups; append-only audit log; job queue.
-- One organization per install, but every table carries org_id (assumption A7).

CREATE TABLE organization (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug        text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    name        text NOT NULL CHECK (name <> ''),
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- A principal is a person or a service identity (an application or AI agent).
CREATE TABLE principal (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        uuid NOT NULL REFERENCES organization(id),
    kind          text NOT NULL CHECK (kind IN ('user', 'service')),
    handle        text NOT NULL CHECK (handle <> ''),
    display_name  text,
    roles         text[] NOT NULL DEFAULT '{}'
                  CHECK (roles <@ ARRAY['reader', 'reviewer', 'policy_owner', 'admin']::text[]),
    disabled      boolean NOT NULL DEFAULT false,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id, handle)
);

-- Access groups gate which sources (and everything derived from them) a principal can see.
CREATE TABLE access_group (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id      uuid NOT NULL REFERENCES organization(id),
    slug        text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    name        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id, slug)
);

CREATE TABLE principal_access_group (
    principal_id     uuid NOT NULL REFERENCES principal(id) ON DELETE CASCADE,
    access_group_id  uuid NOT NULL REFERENCES access_group(id) ON DELETE CASCADE,
    PRIMARY KEY (principal_id, access_group_id)
);

-- ------------------------------------------------------------------ audit log
-- Who or what did each step, when, and with which origin. Rows are never changed.

CREATE TABLE audit_event (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    org_id          uuid NOT NULL REFERENCES organization(id),
    occurred_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_type      text NOT NULL CHECK (actor_type IN ('user', 'ai', 'system')),
    actor_id        text NOT NULL CHECK (actor_id <> ''),
    action          text NOT NULL CHECK (action ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$'),
    subject_type    text NOT NULL CHECK (subject_type <> ''),
    subject_id      text NOT NULL CHECK (subject_id <> ''),
    origin          text CHECK (origin IN (
                        'source_text', 'deterministic', 'ai_extracted', 'ai_inferred',
                        'ai_interpretation', 'human_authored', 'human_reviewed', 'human_decision')),
    model           text,
    prompt_version  text,
    data            jsonb NOT NULL DEFAULT '{}'::jsonb,
    -- The origin must match who acted: AI output can never be recorded as human.
    CHECK (origin IS NULL OR CASE origin
        WHEN 'source_text'       THEN actor_type = 'system'
        WHEN 'deterministic'     THEN actor_type = 'system'
        WHEN 'ai_extracted'      THEN actor_type = 'ai'
        WHEN 'ai_inferred'       THEN actor_type = 'ai'
        WHEN 'ai_interpretation' THEN actor_type = 'ai'
        WHEN 'human_authored'    THEN actor_type = 'user'
        WHEN 'human_reviewed'    THEN actor_type = 'user'
        WHEN 'human_decision'    THEN actor_type = 'user'
    END),
    -- An AI event must say which model acted.
    CHECK (actor_type <> 'ai' OR model IS NOT NULL)
);

CREATE INDEX audit_event_subject ON audit_event (org_id, subject_type, subject_id, id);
CREATE INDEX audit_event_time ON audit_event (org_id, occurred_at);

CREATE FUNCTION audit_event_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_event is append-only (% refused)', TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE TRIGGER audit_event_no_update_delete
    BEFORE UPDATE OR DELETE ON audit_event
    FOR EACH ROW EXECUTE FUNCTION audit_event_append_only();

CREATE TRIGGER audit_event_no_truncate
    BEFORE TRUNCATE ON audit_event
    FOR EACH STATEMENT EXECUTE FUNCTION audit_event_append_only();

-- ------------------------------------------------------------------ job queue
-- Workers claim jobs with SELECT ... FOR UPDATE SKIP LOCKED. A running job whose
-- heartbeat is stale goes back in the queue.

CREATE TABLE job (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id            uuid NOT NULL REFERENCES organization(id),
    kind              text NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$'),
    payload           jsonb NOT NULL DEFAULT '{}'::jsonb,
    status            text NOT NULL DEFAULT 'queued'
                      CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    attempts          integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts      integer NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    run_after         timestamptz NOT NULL DEFAULT now(),
    progress          numeric(5, 2) NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    progress_message  text,
    result            jsonb,
    error             text,
    locked_by         text,
    locked_at         timestamptz,
    heartbeat_at      timestamptz,
    created_by        text NOT NULL CHECK (created_by <> ''),
    created_at        timestamptz NOT NULL DEFAULT now(),
    started_at        timestamptz,
    finished_at       timestamptz,
    CHECK ((status = 'running') = (locked_by IS NOT NULL))
);

CREATE INDEX job_ready ON job (run_after, created_at) WHERE status = 'queued';
CREATE INDEX job_running ON job (heartbeat_at) WHERE status = 'running';
