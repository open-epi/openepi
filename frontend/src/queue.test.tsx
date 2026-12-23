// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { parse } from "./App";
import { ReviewQueue } from "./pages/ReviewQueue";
import { route } from "./test-support";

afterEach(() => vi.unstubAllGlobals());

const V = "33333333-3333-4333-8333-333333333333";
const item = (over: Record<string, unknown>) => ({
  subject_kind: "statement", id: "s1", detail: "prohibition", text: "Staff must not accept large gifts.",
  quote: "must not accept gifts worth more than 50 dollars", version_id: V, char_start: 30, char_end: 78,
  document_title: "Code of Conduct", provision_heading: "1 Gifts", assessment_id: null, to_document: null,
  to_heading: null, to_quote: null, review_state: "unreviewed", created_at: "2026-01-01T00:00:00Z", ...over,
}); // prettier-ignore

describe("review queue", () => {
  it("lists waiting statements; confirming one takes it off the list", async () => {
    const seen = route({
      "GET /v1/review-queue": [item({}), item({ id: "s2", text: "Keep records.", review_state: "needs_policy_owner" })],
      "POST /v1/reviews": {
        id: "r1", subject_kind: "statement", subject_id: "s1", reviewer_id: "x", reviewer: "dana",
        verdict: "confirmed", comment: null, amended_text: null, decision_authority: false,
        created_at: "2026-01-01T00:00:00Z",
      },
    }); // prettier-ignore
    render(<ReviewQueue roles={["reviewer"]} />);
    const card = await screen.findByRole("article", { name: "Staff must not accept large gifts." });
    expect(within(card).getByRole("link", { name: "Code of Conduct" })).toHaveAttribute(
      "href",
      `#/versions/${V}?at=30-78`,
    );
    expect(screen.getByRole("article", { name: "Keep records." })).toHaveTextContent("needs policy owner");
    const query = new URL(seen[0].url).searchParams;
    expect(query.get("kind")).toBe("statement");
    expect(query.getAll("state")).toEqual(["unreviewed", "needs_policy_owner"]);

    await userEvent.click(within(card).getByRole("button", { name: "Review this" }));
    await userEvent.click(within(card).getByRole("button", { name: "Confirm" }));
    expect(await screen.findAllByRole("article")).toHaveLength(1);
    expect(screen.queryByText("Staff must not accept large gifts.")).toBeNull();
  });

  it("switches to links and shows both ends; says when nothing waits", async () => {
    const seen = route({
      "GET /v1/review-queue": [
        item({ subject_kind: "relationship", id: "l1", detail: "implements", text: "The procedure carries out the rule.",
               to_document: "Gifts procedure", to_heading: "Steps", to_quote: "log every gift" }),
      ],
    }); // prettier-ignore
    render(<ReviewQueue roles={["reader"]} />);
    await userEvent.click(screen.getByRole("tab", { name: "Links" }));
    const card = await screen.findByRole("article", { name: "The procedure carries out the rule." });
    expect(card).toHaveTextContent("log every gift");
    expect(card).toHaveTextContent("Gifts procedure, Steps");
    expect(card).toHaveTextContent("AI inferred");
    expect(new URL(seen.at(-1)!.url).searchParams.get("kind")).toBe("relationship");
    expect(screen.getByText(/You can comment/)).toBeInTheDocument();

    route({ "GET /v1/review-queue": [] });
    await userEvent.click(screen.getByRole("tab", { name: "Findings" }));
    expect(await screen.findByText(/Nothing waiting: no findings/)).toBeInTheDocument();
  });

  it("has a route", () => {
    expect(parse("#/reviews")).toEqual({ page: "reviews" });
  });
});
