-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0007: when a version has no recorded end date, it ends the day before the next version of
-- the same document takes effect. Without this, a superseded version with no end date stayed
-- "in effect" on every later date (found by the SYN-MUNI benchmark, case S23).

CREATE FUNCTION openepi_effective_until(doc uuid, seq integer, effective_to date) RETURNS date
LANGUAGE sql STABLE PARALLEL SAFE AS $$
    SELECT coalesce($3, (
        SELECT min(n.effective_from) - 1
        FROM document_version n
        WHERE n.document_id = $1 AND n.seq > $2
          AND n.effective_from IS NOT NULL AND n.status <> 'draft'))
$$;
