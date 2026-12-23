// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
// What the model produced that no person has settled yet: statements, links between provisions,
// and findings. Each shows its quote in place, and can be reviewed here.
import { useState } from "react";
import { api, detail, type Schemas } from "../api/client";
import { REVIEW_ROLES, ReviewControls } from "./ReviewControls";
import { Failed, Status, useLoad } from "./useLoad";

type Kind = Schemas["QueueItem"]["subject_kind"];
type Item = Schemas["QueueItem"];

const TABS: { kind: Kind; label: string; what: string }[] = [
  { kind: "statement", label: "Statements", what: "requirements, permissions and other statements read from policies" },
  { kind: "relationship", label: "Links", what: "links the model drew between provisions" },
  { kind: "finding", label: "Findings", what: "findings in answers to questions" },
];

const FILTERS = {
  open: { label: "Waiting", states: ["unreviewed", "needs_policy_owner"] },
  needs_policy_owner: { label: "Sent to a policy owner", states: ["needs_policy_owner"] },
} as const;
type Filter = keyof typeof FILTERS;

export function ReviewQueue({ roles }: { roles: string[] }) {
  const [kind, setKind] = useState<Kind>("statement");
  const [filter, setFilter] = useState<Filter>("open");
  const [done, setDone] = useState<Set<string>>(new Set());
  const loaded = useLoad(`${kind}:${filter}`, async () => {
    const { data, error } = await api.GET("/v1/review-queue", {
      params: { query: { kind, state: [...FILTERS[filter].states], limit: 100 } },
    });
    return data ?? new Failed(detail(error, "The review queue could not be loaded."));
  });
  const canJudge = roles.some((r) => REVIEW_ROLES.includes(r));
  const tab = TABS.find((t) => t.kind === kind)!;
  const items = loaded.state === "ok" ? loaded.data.filter((i) => !done.has(i.id)) : [];

  return (
    <main>
      <h1>Review queue</h1>
      <div role="tablist" aria-label="What to review" className="tabs">
        {TABS.map((t) => (
          <button
            key={t.kind}
            type="button"
            role="tab"
            aria-selected={t.kind === kind}
            className={t.kind === kind ? "tab selected" : "tab"}
            onClick={() => setKind(t.kind)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <label className="inline">
        Show
        <select value={filter} onChange={(e) => setFilter(e.target.value as Filter)}>
          {Object.entries(FILTERS).map(([key, f]) => (
            <option key={key} value={key}>
              {f.label}
            </option>
          ))}
        </select>
      </label>
      {!canJudge && (
        <p className="hint">You can comment. Verdicts need the reviewer, policy owner or admin role.</p>
      )}
      <Status loaded={loaded} />
      {loaded.state === "ok" && items.length === 0 && <p>Nothing waiting: no {tab.what} need review.</p>}
      {items.map((item) => (
        <QueueCard
          key={item.id}
          item={item}
          canJudge={canJudge}
          onSettled={() => setDone((d) => new Set(d).add(item.id))}
        />
      ))}
    </main>
  );
}

function QueueCard({ item, canJudge, onSettled }: { item: Item; canJudge: boolean; onSettled: () => void }) {
  const [note, setNote] = useState<string | null>(null);
  const place =
    item.char_start !== null && item.char_end !== null
      ? `#/versions/${item.version_id}?at=${item.char_start}-${item.char_end}`
      : `#/versions/${item.version_id}`;
  return (
    <article className="finding" aria-label={item.text}>
      <header>
        <span className="applicability">{item.detail.replace(/_/g, " ")}</span>
        <span className="labels">
          <span className="label">{item.subject_kind === "relationship" ? "AI inferred" : "AI interpretation"}</span>
          <span className={`label review-${item.review_state}`}>
            {item.review_state === "unreviewed" ? "Not reviewed" : item.review_state.replace(/_/g, " ")}
          </span>
        </span>
      </header>
      <p>{item.text}</p>
      <figure className="evidence">
        <blockquote>{item.quote}</blockquote>
        <figcaption>
          <a href={place} title="Show the quote in the document">
            {item.document_title}
          </a>
          {item.provision_heading ? `, ${item.provision_heading}` : ""}
        </figcaption>
      </figure>
      {item.subject_kind === "relationship" && item.to_quote && (
        <figure className="evidence">
          <blockquote>{item.to_quote}</blockquote>
          <figcaption>
            {item.to_document}
            {item.to_heading ? `, ${item.to_heading}` : ""}
          </figcaption>
        </figure>
      )}
      {item.assessment_id && (
        <p className="hint">
          From <a href={`#/assessments/${item.assessment_id}`}>an answer to a question</a>
        </p>
      )}
      {note && <p className="hint">{note}</p>}
      <ReviewControls
        kind={item.subject_kind}
        subjectId={item.id}
        canJudge={canJudge}
        onReviewed={(r) => {
          if (r.verdict === "comment") setNote(`Your comment was added: “${r.comment ?? ""}”`);
          else if (r.verdict === "needs_policy_owner") setNote("Sent to a policy owner.");
          else onSettled();
        }}
      />
    </article>
  );
}
