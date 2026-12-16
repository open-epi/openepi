-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0002: API tokens; sources and their access groups; documents, immutable document versions
-- and the provision tree parsed from each version's canonical text.

-- ------------------------------------------------------------------ API tokens
-- Only a SHA-256 of each token is stored. Tokens are high-entropy random strings, so a fast
-- hash is appropriate; the prefix lets operators recognise a token without revealing it.

CREATE TABLE api_token (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    principal_id  uuid NOT NULL REFERENCES principal(id) ON DELETE CASCADE,
    name          text NOT NULL CHECK (name <> ''),
    prefix        text NOT NULL CHECK (prefix ~ '^oepi_[A-Za-z0-9_-]{6}$'),
    token_sha256  text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz,
    revoked_at    timestamptz,
    last_used_at  timestamptz
);

-- ------------------------------------------------------------------ sources
-- A source is a registered authoritative origin (an upload collection, a website section).
-- Its access groups decide who can see its documents and everything derived from them.
-- A source with no access groups is visible only to administrators.

CREATE TABLE source (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id      uuid NOT NULL REFERENCES organization(id),
    name        text NOT NULL CHECK (name <> ''),
    kind        text NOT NULL CHECK (kind IN ('upload', 'url')),
    owner       text,
    description text,
    created_by  uuid NOT NULL REFERENCES principal(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id, name)
);

CREATE TABLE source_access (
    source_id        uuid NOT NULL REFERENCES source(id) ON DELETE CASCADE,
    access_group_id  uuid NOT NULL REFERENCES access_group(id) ON DELETE CASCADE,
    PRIMARY KEY (source_id, access_group_id)
);

-- ------------------------------------------------------------------ documents
-- A document is a logical instrument across its versions.

CREATE TABLE document (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id           uuid NOT NULL REFERENCES organization(id),
    source_id        uuid NOT NULL REFERENCES source(id),
    external_ref     text CHECK (external_ref <> ''),
    title            text NOT NULL CHECK (title <> ''),
    instrument_type  text,
    language         text NOT NULL DEFAULT 'en' CHECK (language ~ '^[a-z]{2,3}(-[A-Za-z0-9]+)*$'),
    created_by       uuid NOT NULL REFERENCES principal(id),
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_id, external_ref)
);

CREATE INDEX document_source ON document (source_id, created_at);

-- A document version is immutable bytes (stored by SHA-256) plus the canonical text parsed
-- from them. Only lifecycle fields may change afterwards; see document_version_guard.

CREATE TABLE document_version (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id            uuid NOT NULL REFERENCES organization(id),
    document_id       uuid NOT NULL REFERENCES document(id),
    seq               integer NOT NULL CHECK (seq >= 1),
    sha256            text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    media_type        text NOT NULL CHECK (media_type IN (
                          'application/pdf',
                          'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                          'text/html', 'text/markdown', 'text/plain')),
    size_bytes        bigint NOT NULL CHECK (size_bytes > 0),
    filename          text NOT NULL CHECK (filename <> ''),
    source_url        text,
    retrieved_at      timestamptz NOT NULL DEFAULT now(),
    version_label     text,
    effective_from    date,
    effective_to      date,
    status            text NOT NULL DEFAULT 'current'
                      CHECK (status IN ('current', 'superseded', 'withdrawn', 'draft')),
    parse_status      text NOT NULL DEFAULT 'received'
                      CHECK (parse_status IN ('received', 'parsing', 'parsed', 'failed')),
    parser            text,
    parse_error       text,
    pages             integer CHECK (pages >= 0),
    canonical_text    text,
    canonical_sha256  text CHECK (canonical_sha256 ~ '^[0-9a-f]{64}$'),
    created_by        uuid NOT NULL REFERENCES principal(id),
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, seq),
    UNIQUE (document_id, sha256),
    CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from),
    CHECK ((canonical_text IS NULL) = (canonical_sha256 IS NULL)),
    CHECK (parse_status <> 'parsed' OR canonical_text IS NOT NULL)
);

-- At most one current version per document.
CREATE UNIQUE INDEX document_version_one_current ON document_version (document_id) WHERE status = 'current';

CREATE FUNCTION document_version_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'document versions cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.org_id IS DISTINCT FROM OLD.org_id
       OR NEW.document_id IS DISTINCT FROM OLD.document_id
       OR NEW.seq IS DISTINCT FROM OLD.seq
       OR NEW.sha256 IS DISTINCT FROM OLD.sha256
       OR NEW.media_type IS DISTINCT FROM OLD.media_type
       OR NEW.size_bytes IS DISTINCT FROM OLD.size_bytes
       OR NEW.filename IS DISTINCT FROM OLD.filename
       OR NEW.source_url IS DISTINCT FROM OLD.source_url
       OR NEW.retrieved_at IS DISTINCT FROM OLD.retrieved_at
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'document version % is immutable: only lifecycle fields may change', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    -- Canonical text is written once, by the parser, and never changed.
    IF OLD.canonical_text IS NOT NULL AND (
           NEW.canonical_text IS DISTINCT FROM OLD.canonical_text
        OR NEW.canonical_sha256 IS DISTINCT FROM OLD.canonical_sha256
        OR NEW.parser IS DISTINCT FROM OLD.parser
        OR NEW.pages IS DISTINCT FROM OLD.pages) THEN
        RAISE EXCEPTION 'canonical text of document version % is immutable', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER document_version_guard
    BEFORE UPDATE OR DELETE ON document_version
    FOR EACH ROW EXECUTE FUNCTION document_version_guard();

-- ------------------------------------------------------------------ provisions
-- Located units of a version's canonical text: a heading and everything up to the next
-- heading of the same or a higher level. Offsets are character offsets into canonical_text.
-- `path` is the structural position (e.g. "2.1.3"); `label` is the document's own numbering
-- when the heading has one (e.g. "6.1.1").

CREATE TABLE provision (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id  uuid NOT NULL REFERENCES document_version(id),
    parent_id   uuid REFERENCES provision(id),
    ordinal     integer NOT NULL CHECK (ordinal >= 0),
    path        text NOT NULL CHECK (path ~ '^[0-9]+(\.[0-9]+)*$'),
    label       text,
    heading     text NOT NULL,
    level       integer NOT NULL CHECK (level BETWEEN 0 AND 6),
    char_start  integer NOT NULL CHECK (char_start >= 0),
    char_end    integer NOT NULL,
    page        integer CHECK (page >= 1),
    CHECK (char_end > char_start),
    UNIQUE (version_id, ordinal),
    UNIQUE (version_id, path)
);

CREATE FUNCTION provision_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'provisions are immutable (% refused)', TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE TRIGGER provision_immutable
    BEFORE UPDATE OR DELETE ON provision
    FOR EACH ROW EXECUTE FUNCTION provision_immutable();
