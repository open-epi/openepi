# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
#
# Example access policy for OpenEPI. Copy it and adapt it to your organization.
#
# OpenEPI applies its own rules first (roles, access groups, row-level security). This policy
# can only refuse a request or narrow the principal's roles and access groups for it; it can
# never grant more. Input: see "Using Open Policy Agent" in the README.
#
# OpenEPI reads the package document (data.openepi.authz): `allow` (required), and optional
# `reason`, `roles` and `access_groups`. Rules that are undefined are simply absent.
package openepi.authz

# Service accounts (automation, AI agents) may read and cite evidence, but not change documents,
# versions or sources, and not record human reviews.
service_writes := {
	"create_source", "update_source", "upload_document", "fetch_document", "refetch_document",
	"update_version", "extract_statements", "infer_relationships", "create_review",
}

# Access groups whose content service accounts may not see, even when they are members.
people_only_groups := {"hr-confidential"}

default allow := false

allow if not denied

denied if {
	input.principal.kind == "service"
	input.action in service_writes
}

reason := "service accounts may not change documents or sources, or record reviews" if denied

# Narrow the groups of service accounts; people keep all of theirs (no `access_groups` key).
access_groups := [g.slug |
	some g in input.principal.access_groups
	not g.slug in people_only_groups
] if input.principal.kind == "service"

# Service accounts never act as administrators.
roles := [r | some r in input.principal.roles; r != "admin"] if input.principal.kind == "service"
