-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0015: local sign-in accounts. A person (never a service identity) may have one password,
-- stored only as an Argon2id hash. Repeated failures lock the account for a while.

CREATE TABLE password_credential (
    principal_id     uuid PRIMARY KEY REFERENCES principal(id) ON DELETE CASCADE,
    hash             text NOT NULL CHECK (hash LIKE '$argon2id$%'),
    set_at           timestamptz NOT NULL DEFAULT now(),
    failed_attempts  integer NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
    locked_until     timestamptz
);

-- Sign-in runs before anyone is known, so the app role reads this table directly, as it does
-- api_token. It can never delete a credential; an operator removes it with the principal.
GRANT SELECT, INSERT, UPDATE ON password_credential TO openepi_app;
REVOKE DELETE, TRUNCATE ON password_credential FROM openepi_app;

-- Which tokens a sign-in created, so sign-out and a password change can end those sessions
-- without touching tokens an operator issued for automation.
ALTER TABLE api_token ADD COLUMN kind text NOT NULL DEFAULT 'issued'
    CHECK (kind IN ('issued', 'session'));
ALTER TABLE api_token ADD CONSTRAINT api_token_session_expires
    CHECK (kind = 'issued' OR expires_at IS NOT NULL);
