-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0004: keyword search over provisions, and row-level security on content tables.

-- ------------------------------------------------------------------ search
-- The searchable text of a provision is its own text: its heading and body up to its first
-- child, so a parent section does not match on words that belong to a subsection.

CREATE TABLE provision_search (
    provision_id  uuid PRIMARY KEY REFERENCES provision(id),
    version_id    uuid NOT NULL REFERENCES document_version(id),
    ts_config     regconfig NOT NULL,
    body          text NOT NULL,
    tsv           tsvector GENERATED ALWAYS AS (to_tsvector(ts_config, body)) STORED
);

CREATE INDEX provision_search_tsv ON provision_search USING gin (tsv);
CREATE INDEX provision_search_version ON provision_search (version_id);

-- Backfill versions parsed before this migration.
INSERT INTO provision_search (provision_id, version_id, ts_config, body)
SELECT p.id, p.version_id,
       CASE WHEN d.language LIKE 'en%' THEN 'english'::regconfig
            WHEN d.language LIKE 'fr%' THEN 'french'::regconfig
            ELSE 'simple'::regconfig END,
       substr(v.canonical_text, p.char_start + 1,
              coalesce((SELECT min(c.char_start) FROM provision c WHERE c.parent_id = p.id), p.char_end)
              - p.char_start)
FROM provision p
JOIN document_version v ON v.id = p.version_id
JOIN document d ON d.id = v.document_id;

-- ------------------------------------------------------------------ the application role
-- The API runs its queries as this role (SET ROLE after connecting). It owns nothing and
-- cannot bypass row-level security, so the policies below hold even if an application
-- query forgets its own visibility filter. Migrations, the worker and operator commands run
-- as the owning role, which the policies do not restrict.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'openepi_app') THEN
        CREATE ROLE openepi_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END;
$$;

GRANT openepi_app TO CURRENT_USER;
GRANT USAGE ON SCHEMA public TO openepi_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO openepi_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO openepi_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO openepi_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO openepi_app;
-- The migration ledger is not the application's business.
REVOKE ALL ON schema_migration FROM openepi_app;

-- ------------------------------------------------------------------ row-level security
-- The API sets these per transaction, after authenticating the caller:
--   openepi.org_id  the caller's organization
--   openepi.admin   'on' for administrators
--   openepi.groups  the caller's access groups, as a uuid[] literal
-- When they are not set, the application role sees no content at all (fail closed).

CREATE FUNCTION openepi_can_see_source(org uuid, src uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT org = nullif(current_setting('openepi.org_id', true), '')::uuid
       AND (coalesce(current_setting('openepi.admin', true), '') = 'on'
            OR EXISTS (
                SELECT 1 FROM source_access sa
                WHERE sa.source_id = src
                  AND sa.access_group_id = ANY (
                      coalesce(nullif(current_setting('openepi.groups', true), ''), '{}')::uuid[])))
$$;

ALTER TABLE source ENABLE ROW LEVEL SECURITY;
CREATE POLICY source_visible ON source TO openepi_app
    USING (openepi_can_see_source(org_id, id))
    -- A new source has no access groups yet, so only an administrator of the org may insert.
    WITH CHECK (org_id = nullif(current_setting('openepi.org_id', true), '')::uuid
                AND coalesce(current_setting('openepi.admin', true), '') = 'on');

ALTER TABLE document ENABLE ROW LEVEL SECURITY;
CREATE POLICY document_visible ON document TO openepi_app
    USING (openepi_can_see_source(org_id, source_id));

ALTER TABLE document_version ENABLE ROW LEVEL SECURITY;
CREATE POLICY document_version_visible ON document_version TO openepi_app
    USING (EXISTS (SELECT 1 FROM document d WHERE d.id = document_id AND d.org_id = document_version.org_id));

ALTER TABLE provision ENABLE ROW LEVEL SECURITY;
CREATE POLICY provision_visible ON provision TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id));

ALTER TABLE provision_search ENABLE ROW LEVEL SECURITY;
CREATE POLICY provision_search_visible ON provision_search TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id));

ALTER TABLE evidence ENABLE ROW LEVEL SECURITY;
CREATE POLICY evidence_visible ON evidence TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id AND v.org_id = evidence.org_id));
