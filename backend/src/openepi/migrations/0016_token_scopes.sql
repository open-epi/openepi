-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0016: scoped API tokens. A token may be limited to some of its owner's roles and access
-- groups. NULL means "all of the owner's", decided at each request, so a token never has more
-- than its owner has now. Scopes can only narrow; they never grant.

ALTER TABLE api_token
    ADD COLUMN roles text[]
        CHECK (roles <@ ARRAY['reader', 'reviewer', 'policy_owner', 'admin']::text[]),
    ADD COLUMN access_groups uuid[],
    ADD COLUMN created_by uuid REFERENCES principal(id) ON DELETE SET NULL;

COMMENT ON COLUMN api_token.roles IS 'Roles this token may use; NULL: all of its principal''s';
COMMENT ON COLUMN api_token.access_groups IS 'Access groups this token may use; NULL: all of its principal''s';
COMMENT ON COLUMN api_token.created_by IS 'The principal whose token created it; NULL: an operator or a sign-in';
