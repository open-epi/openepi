// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { session } from "./api/client";
import { App } from "./App";
import { type Envelope, OUTCOMES, type Outcome } from "./envelope";
import { AssessmentView } from "./pages/AssessmentView";
import { SignIn } from "./pages/SignIn";

type Reply = { status: number; body: unknown };

/** Answers fetch calls in order and records each request. */
function serve(...replies: Reply[]) {
  const seen: Request[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      seen.push(input);
      const next = replies.length > 1 ? replies.shift()! : replies[0];
      return new Response(JSON.stringify(next.body), {
        status: next.status,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return seen;
}

afterEach(() => vi.unstubAllGlobals());

const ID = "6f1c2c8e-1b1a-4c1e-9d3e-2a4b5c6d7e8f";

function envelope(outcome: Outcome): Envelope {
  return {
    outcome,
    outcome_basis: "test",
    authority_notice: "Machine-generated analysis of the cited sources. Not an organizational decision.",
    summary: "Gifts from suppliers are limited.",
    items: [
      {
        finding_id: "f1", kind: "applicable_requirement", applicability: "applies", statement_kind: "prohibition",
        text: "Employees may not accept gifts over 50 dollars.", responsible_actor: null, conditions: [],
        origin: "ai_interpretation", review_state: "unreviewed", via_relationships: [],
        evidence: [{
          document_id: "d", document_title: "Code of Conduct", version_id: "v", version_label: "2023",
          provision_id: "p", provision_path: "2.2", provision_heading: "2.2 Gifts",
          quote: "must not accept gifts worth more than 50 dollars", char_start: 1, char_end: 49,
          verification: { status: "verified" },
        }],
      },
    ],
    missing_information: outcome === "conditional" ? [{ fact: "the value of the gift", needed_for: ["f1"] }] : [],
    potential_conflicts: [],
    human_review_required: [],
    sources_considered: [{ document_id: "d", document_title: "Code of Conduct", version_id: "v", version_label: "2023", status: "current" }],
    verification: { all_citations_verified: true, unverified_items_removed: 0 },
  }; // prettier-ignore
}

function assessment(status: "pending" | "done", outcome: Outcome = "supported") {
  return {
    id: ID, question: "Can I accept a gift?", situation: null, as_of: "2026-12-23", created_at: "x", job_id: null,
    status, outcome: status === "done" ? outcome : null, authority_notice: "n",
    result: status === "done" ? envelope(outcome) : null, error: null, completed_at: null,
  }; // prettier-ignore
}

describe("sign-in", () => {
  it("shows the server's refusal and keeps no token", async () => {
    serve({ status: 401, body: { detail: "sign-in refused: check the organization, handle and password" } });
    const done = vi.fn();
    render(<SignIn onSignedIn={done} />);
    await userEvent.type(screen.getByLabelText("Organization"), "example");
    await userEvent.type(screen.getByLabelText("Handle"), "dana");
    await userEvent.type(screen.getByLabelText("Password"), "wrong password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("sign-in refused");
    expect(done).not.toHaveBeenCalled();
    expect(session.token).toBeNull();
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  it("keeps the token for this tab and sends it on later requests", async () => {
    const seen = serve({ status: 200, body: { token: "oepi_abc", token_type: "bearer", expires_at: "x", principal_id: "p" } });
    const done = vi.fn();
    render(<SignIn onSignedIn={done} />);
    await userEvent.type(screen.getByLabelText("Organization"), "example");
    await userEvent.type(screen.getByLabelText("Handle"), "dana");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse battery staple");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await vi.waitFor(() => expect(done).toHaveBeenCalled());
    expect(session.token).toBe("oepi_abc");
    expect(await seen[0].json()).toEqual({ org: "example", handle: "dana", password: "correct horse battery staple" });
  });

  it("the app asks to sign in when there is no token", async () => {
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Sign in to OpenEPI" })).toBeInTheDocument();
  });
});

describe("assessment page", () => {
  it("waits while pending, then shows the outcome, the notice and the verified quote", async () => {
    session.set("oepi_abc");
    const seen = serve({ status: 200, body: assessment("pending") }, { status: 200, body: assessment("done", "conditional") });
    render(<AssessmentView id={ID} pollMs={10} />);
    expect(await screen.findByText(/Reading the policies/)).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Depends on conditions" })).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("Not an organizational decision");
    expect(screen.getByText("must not accept gifts worth more than 50 dollars")).toBeInTheDocument();
    expect(screen.getByText("Quote verified")).toBeInTheDocument();
    expect(screen.getByText("AI interpretation")).toBeInTheDocument();
    expect(screen.getByText("Not reviewed")).toBeInTheDocument();
    expect(screen.getByText("the value of the gift")).toBeInTheDocument();
    expect(seen[0].headers.get("Authorization")).toBe("Bearer oepi_abc");
  });

  it("renders all six outcomes distinctly and never as a decision", async () => {
    const outcomes = Object.keys(OUTCOMES) as Outcome[];
    expect(outcomes).toHaveLength(6);
    const shown = new Set<string>();
    for (const outcome of outcomes) {
      serve({ status: 200, body: assessment("done", outcome) });
      const { unmount, container } = render(<AssessmentView id={ID} />);
      const heading = await screen.findByRole("heading", { name: OUTCOMES[outcome].label });
      const box = container.querySelector(".outcome") as HTMLElement;
      shown.add(`${heading.textContent}|${box.className}|${box.querySelector(".symbol")?.textContent}`);
      expect(box.textContent?.toLowerCase()).not.toMatch(/approv|allowed|permitted|compliant|authori[sz]/);
      unmount();
    }
    expect(shown.size).toBe(6);
  });

  it("shows the API's message when the assessment is not found", async () => {
    serve({ status: 404, body: { detail: "assessment not found" } });
    render(<AssessmentView id={ID} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("assessment not found");
  });
});
