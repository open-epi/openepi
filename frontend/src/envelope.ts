// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
// The assessment envelope (planning 05 §10), as GET /v1/assessments/{id} returns it in `result`.
// The API types it as an open object, so its shape is written out here.

export type Outcome =
  | "supported"
  | "conditional"
  | "potentially_inconsistent"
  | "conflicting_requirements"
  | "insufficient_information"
  | "human_review_required";

export interface Evidence {
  document_id: string;
  document_title: string;
  version_id: string;
  version_label: string | null;
  provision_id: string;
  provision_path: string | null;
  provision_heading: string | null;
  quote: string;
  char_start: number;
  char_end: number;
  verification: { status: string };
}

export interface Finding {
  finding_id: string;
  kind: string;
  applicability: "applies" | "applies_if" | "does_not_apply" | "cannot_determine";
  statement_kind: string;
  text: string;
  responsible_actor: string | null;
  conditions: string[];
  origin: string;
  review_state: string;
  evidence: Evidence[];
  via_relationships: { type: string; mention?: string; origin: string }[];
}

export interface Envelope {
  outcome: Outcome;
  outcome_basis: string;
  authority_notice: string;
  summary: string;
  items: Finding[];
  missing_information: { fact: string; needed_for: string[] }[];
  potential_conflicts: { finding_ids: string[]; reason: string }[];
  human_review_required: { reason: string; suggested_reviewer_role: string }[];
  sources_considered: {
    document_id: string;
    document_title: string;
    version_id: string;
    version_label: string | null;
    status: string;
  }[];
  verification: { all_citations_verified: boolean; unverified_items_removed: number };
}

/** How each outcome is shown: a distinct name, symbol and tone, never "approved" or "allowed". */
export const OUTCOMES: Record<Outcome, { label: string; symbol: string; tone: string; meaning: string }> = {
  supported: {
    label: "Supported by policy text",
    symbol: "●",
    tone: "supported",
    meaning: "The cited provisions bear on the question and no condition or gap was found.",
  },
  conditional: {
    label: "Depends on conditions",
    symbol: "◐",
    tone: "conditional",
    meaning: "The cited provisions apply only if certain conditions hold. Check them below.",
  },
  potentially_inconsistent: {
    label: "Potentially inconsistent",
    symbol: "▲",
    tone: "inconsistent",
    meaning: "What was described may not fit what the cited provisions require.",
  },
  conflicting_requirements: {
    label: "Conflicting requirements",
    symbol: "✕",
    tone: "conflict",
    meaning: "Cited provisions appear to require different things.",
  },
  insufficient_information: {
    label: "Not enough information",
    symbol: "?",
    tone: "insufficient",
    meaning: "No verified policy text answers this, or facts are missing. OpenEPI does not guess.",
  },
  human_review_required: {
    label: "Needs human review",
    symbol: "!",
    tone: "review",
    meaning: "A person with the right role should look at this before anyone relies on it.",
  },
};

export const APPLICABILITY: Record<Finding["applicability"], string> = {
  applies: "Applies",
  applies_if: "Applies if conditions hold",
  does_not_apply: "Does not apply",
  cannot_determine: "Cannot tell",
};
