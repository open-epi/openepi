# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
package openepi.authz_test

import data.openepi.authz

person := {"kind": "user", "roles": ["admin"], "access_groups": [{"id": "1", "slug": "hr-confidential"}]}

bot := {"kind": "service", "roles": ["reader", "admin"], "access_groups": [
	{"id": "1", "slug": "hr-confidential"},
	{"id": "2", "slug": "finance"},
]}

test_people_keep_everything if {
	d := authz with input as {"action": "update_version", "principal": person}
	d.allow
	not d.access_groups
	not d.roles
}

test_service_reads_with_narrowed_groups_and_roles if {
	d := authz with input as {"action": "search", "principal": bot}
	d.allow
	d.access_groups == ["finance"]
	d.roles == ["reader"]
}

test_service_may_not_write if {
	d := authz with input as {"action": "upload_document", "principal": bot}
	not d.allow
	d.reason == "service accounts may not change documents or sources, or record reviews"
}

test_service_may_not_review if {
	d := authz with input as {"action": "create_review", "principal": bot}
	not d.allow
}
