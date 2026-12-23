// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
// Recording a judgement on an AI-produced record. The record itself never changes; the review
// is added beside it and the audit log keeps who said what.
import { type FormEvent, useState } from "react";
import { api, detail, type Schemas } from "../api/client";

type Verdict = Schemas["ReviewRequest"]["verdict"];
type Kind = Schemas["ReviewRequest"]["subject_kind"];

const CHOICES: { verdict: Verdict; label: string }[] = [
  { verdict: "confirmed", label: "Confirm" },
  { verdict: "rejected", label: "Reject" },
  { verdict: "needs_policy_owner", label: "Needs a policy owner" },
];

export const VERDICT_TEXT: Record<string, string> = {
  confirmed: "confirmed",
  rejected: "rejected",
  amended: "amended",
  needs_policy_owner: "sent to a policy owner",
  comment: "commented on",
};

export const REVIEW_ROLES = ["reviewer", "policy_owner", "admin"];

export function ReviewControls({
  kind,
  subjectId,
  canJudge,
  onReviewed,
}: {
  kind: Kind;
  subjectId: string;
  canJudge: boolean;
  onReviewed: (review: Schemas["Review"]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [comment, setComment] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function send(verdict: Verdict) {
    setBusy(true);
    setError(null);
    const { data, error: failed } = await api.POST("/v1/reviews", {
      body: { subject_kind: kind, subject_id: subjectId, verdict, comment: comment.trim() || null, decision_authority: false },
    });
    setBusy(false);
    if (!data) {
      setError(detail(failed, "The review could not be recorded."));
      return;
    }
    setComment("");
    setOpen(false);
    onReviewed(data);
  }

  function commentOnly(e: FormEvent) {
    e.preventDefault();
    if (comment.trim()) void send("comment");
  }

  if (!open)
    return (
      <button type="button" className="link" onClick={() => setOpen(true)}>
        {canJudge ? "Review this" : "Comment"}
      </button>
    );
  return (
    <form className="review" onSubmit={commentOnly} aria-label="Review">
      <label>
        Comment {canJudge ? "(optional with a verdict)" : ""}
        <textarea value={comment} onChange={(e) => setComment(e.target.value)} rows={2} maxLength={4000} />
      </label>
      <div className="actions">
        {canJudge &&
          CHOICES.map((c) => (
            <button key={c.verdict} type="button" disabled={busy} onClick={() => void send(c.verdict)}>
              {c.label}
            </button>
          ))}
        <button type="submit" disabled={busy || !comment.trim()}>
          Add comment
        </button>
        <button type="button" className="link" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </form>
  );
}
