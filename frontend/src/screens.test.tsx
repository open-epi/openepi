// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { parse } from "./App";
import { AssessmentView } from "./pages/AssessmentView";
import { EvidenceView } from "./pages/EvidenceView";
import { DocumentVersions, SourceDocuments, SourceList } from "./pages/Sources";
import { segments, skipHeading, VersionView } from "./pages/VersionView";
import { route } from "./test-support";

afterEach(() => vi.unstubAllGlobals());

const S = "11111111-1111-4111-8111-111111111111";
const D = "22222222-2222-4222-8222-222222222222";
const V = "33333333-3333-4333-8333-333333333333";
const E = "44444444-4444-4444-8444-444444444444";
const A = "55555555-5555-4555-8555-555555555555";

const source = {
  id: S, name: "HR policies", kind: "internal", owner: "People team", description: null,
  access_groups: [], model_use: "allowed", created_at: "2026-01-01T00:00:00Z",
}; // prettier-ignore
const doc = {
  id: D, source_id: S, external_ref: "HR-001", title: "Code of Conduct", instrument_type: null,
  language: "en", created_at: "2026-01-01T00:00:00Z", current_seq: 2, current_version_id: V,
}; // prettier-ignore
const TEXT = "Code of Conduct\n1 Gifts\nStaff must not accept gifts worth more than 50 dollars.\n2 Records\nKeep records.";
const version = {
  id: V, document_id: D, seq: 2, sha256: "a".repeat(64), media_type: "text/markdown", size_bytes: 99,
  filename: "conduct.md", source_url: null, retrieved_at: "2026-01-01T00:00:00Z", version_label: "2024",
  effective_from: "2024-01-01", effective_to: null, status: "current", parse_status: "parsed", parser: "md",
  parse_error: null, pages: null, canonical_sha256: "b".repeat(64), created_at: "2026-01-01T00:00:00Z",
}; // prettier-ignore
const at = (s: string) => TEXT.indexOf(s);
const provisions = [
  { id: "p1", parent_id: null, ordinal: 1, path: "1", label: "1", heading: "Gifts", level: 1,
    char_start: at("1 Gifts") - 1, char_end: at("2 Records"), page: null, injection_suspected: false },
  { id: "p2", parent_id: null, ordinal: 2, path: "2", label: "2", heading: "Records", level: 1,
    char_start: at("2 Records"), char_end: TEXT.length, page: null, injection_suspected: true },
]; // prettier-ignore
const QUOTE = "must not accept gifts worth more than 50 dollars";

describe("sources and documents", () => {
  it("lists the sources you can see, then a source's documents, then a document's versions", async () => {
    route({
      "GET /v1/sources": [source],
      [`GET /v1/sources/${S}`]: source,
      [`GET /v1/sources/${S}/documents`]: [doc],
      [`GET /v1/documents/${D}`]: doc,
      [`GET /v1/documents/${D}/versions`]: [version],
    });
    const list = render(<SourceList />);
    expect(await screen.findByRole("link", { name: "HR policies" })).toHaveAttribute("href", `#/sources/${S}`);
    expect(screen.getByText("AI may read")).toBeInTheDocument();
    list.unmount();

    const docs = render(<SourceDocuments id={S} />);
    expect(await screen.findByRole("link", { name: "Code of Conduct" })).toHaveAttribute("href", `#/documents/${D}`);
    docs.unmount();

    render(<DocumentVersions id={D} />);
    const link = await screen.findByRole("link", { name: "2 (2024)" });
    expect(link).toHaveAttribute("href", `#/versions/${V}`);
    expect(screen.getByText("from 2024-01-01")).toBeInTheDocument();
  });

  it("says so when there is nothing to see", async () => {
    route({ "GET /v1/sources": [] });
    render(<SourceList />);
    expect(await screen.findByText(/No sources you can see yet/)).toBeInTheDocument();
  });

  it("shows the API's message when a source is not visible", async () => {
    route({});
    render(<SourceDocuments id={S} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("not found");
  });
});

describe("a version's text", () => {
  it("is split at each provision so every character is shown once", () => {
    const parts = segments(provisions, TEXT.length);
    expect(parts.map((p) => TEXT.slice(p.start, p.end)).join("")).toBe(TEXT);
    expect(parts[0].provision).toBeNull(); // the title before the first provision
  });

  it("leaves out a heading line that is already shown as the heading, and nothing else", () => {
    const text = "\n## 1 Gifts\nStaff must not.";
    expect(text.slice(skipHeading(text, 0, text.length, "1 Gifts"))).toBe("\nStaff must not.");
    expect(skipHeading(text, 0, text.length, "Records")).toBe(0);
  });

  it("shows provisions under their headings, flags suspected instructions, and highlights a quote", async () => {
    route({
      [`GET /v1/document-versions/${V}`]: version,
      [`GET /v1/document-versions/${V}/provisions`]: provisions,
      [`GET /v1/document-versions/${V}/text`]: { version_id: V, start: 0, end: TEXT.length, text: TEXT },
      [`GET /v1/documents/${D}`]: doc,
    });
    render(<VersionView id={V} at={{ start: at(QUOTE), end: at(QUOTE) + QUOTE.length }} />);
    expect(await screen.findByRole("heading", { name: "1 Gifts" })).toBeInTheDocument();
    expect(screen.getAllByText(/1 Gifts/)).toHaveLength(1); // not repeated in the text below it
    expect(screen.getByRole("heading", { name: /2 Records/ })).toHaveTextContent("Possible instruction to AI");
    const mark = document.querySelector("mark");
    expect(mark).toHaveTextContent(QUOTE);
    expect(mark?.textContent).toBe(QUOTE);
  });
});

describe("evidence", () => {
  const evidence = {
    id: E, document_id: D, document_title: "Code of Conduct", external_ref: "HR-001", version_id: V, seq: 2,
    version_label: "2024", version_status: "current", effective_from: "2024-01-01", effective_to: null,
    source_url: null, retrieved_at: "2026-01-01T00:00:00Z", version_sha256: "a".repeat(64),
    canonical_sha256: "b".repeat(64), provision_id: "p1", provision_path: "1", provision_label: "1",
    provision_heading: "Gifts", page: null, char_start: at(QUOTE), char_end: at(QUOTE) + QUOTE.length,
    quote: QUOTE, quote_sha256: "c".repeat(64), actor_type: "human", actor_id: "x",
    created_at: "2026-01-02T00:00:00Z", context_before: "Staff ", context_after: ".",
  }; // prettier-ignore

  it("shows the quote in context, links to its place, and runs the check again on request", async () => {
    const seen = route({
      [`GET /v1/evidence/${E}`]: evidence,
      [`GET /v1/evidence/${E}/verify`]: {
        evidence_id: E, status: "text_altered", level: 2, quote_matches_span: true, text_hash_matches: false,
        source_hash_matches: true, in_effect: true, as_of: null, verified_at: "2026-02-01T00:00:00Z",
        verifier: "openepi", details: ["canonical text hash differs"],
      },
    }); // prettier-ignore
    render(<EvidenceView id={E} />);
    expect(await screen.findByText(QUOTE)).toContainHTML("mark");
    expect(screen.getByRole("link", { name: "Code of Conduct" })).toHaveAttribute(
      "href",
      `#/versions/${V}?at=${evidence.char_start}-${evidence.char_end}`,
    );
    expect(screen.queryByRole("region", { name: "Verification" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Check it again now" }));
    const check = await screen.findByRole("region", { name: "Verification" });
    expect(check).toHaveTextContent("The stored text has changed");
    expect(check).toHaveTextContent("Text unchanged: no");
    expect(seen.at(-1)?.url).toContain(`/v1/evidence/${E}/verify`);
  });
});

describe("reviewing a finding", () => {
  const assessment = (env: unknown) => ({
    id: A, status: "done", question: "Gifts?", situation: null, as_of: "2026-01-01", result: env,
    error: null, created_at: "2026-01-01T00:00:00Z", completed_at: "2026-01-01T00:00:01Z",
  }); // prettier-ignore
  const env = {
    outcome: "supported", outcome_basis: "x", authority_notice: "Not an organizational decision.", summary: "s",
    items: [{
      finding_id: "f1", kind: "applicable_requirement", applicability: "applies", statement_kind: "prohibition",
      text: "No gifts over 50 dollars.", responsible_actor: null, conditions: [], origin: "ai_interpretation",
      review_state: "unreviewed", via_relationships: [],
      evidence: [{ document_id: D, document_title: "Code of Conduct", version_id: V, version_label: "2024",
        provision_id: "p1", provision_path: "1", provision_heading: "Gifts", quote: QUOTE,
        char_start: 30, char_end: 78, verification: { status: "verified" } }],
    }],
    missing_information: [], potential_conflicts: [], human_review_required: [], sources_considered: [],
    verification: { all_citations_verified: true, unverified_items_removed: 0 },
  }; // prettier-ignore

  it("a reviewer confirms it; the review is sent and shown beside the unchanged finding", async () => {
    const seen = route({
      [`GET /v1/assessments/${A}`]: assessment(env),
      "POST /v1/reviews": {
        id: "r1", subject_kind: "finding", subject_id: "f1", reviewer_id: "x", reviewer: "dana",
        verdict: "confirmed", comment: "Matches the code.", amended_text: null, decision_authority: false,
        created_at: "2026-01-01T00:00:00Z",
      },
    }); // prettier-ignore
    render(<AssessmentView id={A} roles={["reviewer"]} />);
    const card = (await screen.findByText("No gifts over 50 dollars.")).closest("article")!;
    expect(within(card).getByRole("link", { name: "Code of Conduct" })).toHaveAttribute(
      "href",
      `#/versions/${V}?at=30-78`,
    );
    expect(within(card).getByText("Not reviewed")).toBeInTheDocument();
    await userEvent.click(within(card).getByRole("button", { name: "Review this" }));
    await userEvent.type(within(card).getByLabelText(/Comment/), "Matches the code.");
    await userEvent.click(within(card).getByRole("button", { name: "Confirm" }));
    expect(await within(card).findByText("confirmed by you")).toBeInTheDocument();
    expect(within(card).getByText(/You confirmed this: “Matches the code.”/)).toBeInTheDocument();
    const sent = seen.find((r) => r.method === "POST")!;
    expect(await sent.json()).toEqual({
      subject_kind: "finding", subject_id: "f1", verdict: "confirmed", comment: "Matches the code.",
      decision_authority: false,
    }); // prettier-ignore
    expect(within(card).getByText("No gifts over 50 dollars.")).toBeInTheDocument();
  });

  it("someone without a review role can only comment", async () => {
    route({ [`GET /v1/assessments/${A}`]: assessment(env) });
    render(<AssessmentView id={A} roles={["reader"]} />);
    await userEvent.click(await screen.findByRole("button", { name: "Comment" }));
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(screen.getByRole("button", { name: "Add comment" })).toBeDisabled();
  });
});

describe("routes", () => {
  it("parses each page, and anything else goes to Ask", () => {
    expect(parse("#/sources")).toEqual({ page: "sources" });
    expect(parse(`#/sources/${S}`)).toEqual({ page: "source", id: S });
    expect(parse(`#/documents/${D}`)).toEqual({ page: "document", id: D });
    expect(parse(`#/versions/${V}`)).toEqual({ page: "version", id: V, at: undefined });
    expect(parse(`#/versions/${V}?at=5-9`)).toEqual({ page: "version", id: V, at: { start: 5, end: 9 } });
    expect(parse(`#/versions/${V}?at=9-5`)).toEqual({ page: "version", id: V, at: undefined });
    expect(parse(`#/evidence/${E}`)).toEqual({ page: "evidence", id: E });
    expect(parse(`#/assessments/${A}`)).toEqual({ page: "assessment", id: A });
    expect(parse("#/sources/../etc")).toEqual({ page: "ask" });
    expect(parse("#/assessments/not-an-id")).toEqual({ page: "ask" });
  });
});
