// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useState } from "react";
import { type Assessment, api, detail, type Schemas } from "../api/client";
import { APPLICABILITY, type Envelope, type Finding, OUTCOMES } from "../envelope";
import { REVIEW_ROLES, ReviewControls, VERDICT_TEXT } from "./ReviewControls";

const POLL_MS = 1500;

export function AssessmentView({
  id,
  roles = [],
  pollMs = POLL_MS,
}: {
  id: string;
  roles?: string[];
  pollMs?: number;
}) {
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function load() {
      const { data, error: failed } = await api.GET("/v1/assessments/{assessment_id}", {
        params: { path: { assessment_id: id } },
      });
      if (stopped) return;
      if (!data) {
        setError(detail(failed, "This assessment could not be loaded."));
        return;
      }
      setAssessment(data);
      if (data.status === "pending") timer = setTimeout(load, pollMs);
    }
    void load();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [id, pollMs]);

  if (error)
    return (
      <main>
        <p role="alert" className="error">
          {error}
        </p>
      </main>
    );
  if (!assessment) return <main aria-busy="true">Loading…</main>;
  return (
    <main>
      <h1>{assessment.question}</h1>
      {assessment.situation && <p className="situation">{assessment.situation}</p>}
      <p className="hint">Policies in effect on {assessment.as_of}</p>
      {assessment.status === "pending" && (
        <p aria-busy="true" className="pending">
          Reading the policies… this can take a minute.
        </p>
      )}
      {assessment.status === "failed" && (
        <p role="alert" className="error">
          The assessment could not be completed: {assessment.error ?? "unknown error"}
        </p>
      )}
      {assessment.status === "done" && assessment.result && (
        <Result envelope={assessment.result as unknown as Envelope} canJudge={roles.some((r) => REVIEW_ROLES.includes(r))} />
      )}
    </main>
  );
}

function Result({ envelope, canJudge }: { envelope: Envelope; canJudge: boolean }) {
  const outcome = OUTCOMES[envelope.outcome];
  return (
    <>
      <section className={`outcome tone-${outcome.tone}`} aria-label="Outcome">
        <span className="symbol" aria-hidden="true">
          {outcome.symbol}
        </span>
        <div>
          <h2>{outcome.label}</h2>
          <p>{outcome.meaning}</p>
        </div>
      </section>
      <p className="notice" role="note">
        {envelope.authority_notice}
      </p>
      <p>{envelope.summary}</p>

      {envelope.missing_information.length > 0 && (
        <section aria-label="Missing information">
          <h2>What OpenEPI would need to know</h2>
          <ul>
            {envelope.missing_information.map((m) => (
              <li key={m.fact}>{m.fact}</li>
            ))}
          </ul>
        </section>
      )}
      {envelope.potential_conflicts.length > 0 && (
        <section aria-label="Potential conflicts">
          <h2>Potential conflicts</h2>
          <ul>
            {envelope.potential_conflicts.map((c) => (
              <li key={c.finding_ids.join()}>{c.reason}</li>
            ))}
          </ul>
        </section>
      )}
      {envelope.human_review_required.length > 0 && (
        <section aria-label="Review needed">
          <h2>Why a person should review this</h2>
          <ul>
            {envelope.human_review_required.map((r) => (
              <li key={r.reason}>
                {r.reason} <span className="hint">(suggested: {r.suggested_reviewer_role.replace("_", " ")})</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-label="Findings">
        <h2>Policy text that bears on it</h2>
        {envelope.items.length === 0 && <p>No verified policy text was found.</p>}
        {envelope.items.map((f) => (
          <FindingCard key={f.finding_id} finding={f} canJudge={canJudge} />
        ))}
      </section>

      <details>
        <summary>Documents considered ({envelope.sources_considered.length})</summary>
        <ul>
          {envelope.sources_considered.map((s) => (
            <li key={s.version_id}>
              {s.document_title}
              {s.version_label ? `, version ${s.version_label}` : ""} ({s.status})
            </li>
          ))}
        </ul>
      </details>
    </>
  );
}

function FindingCard({ finding, canJudge }: { finding: Finding; canJudge: boolean }) {
  const [reviews, setReviews] = useState<Schemas["Review"][]>([]);
  return (
    <article className="finding">
      <header>
        <span className={`applicability ${finding.applicability}`}>{APPLICABILITY[finding.applicability]}</span>
        <span className="labels">
          <span className="label" title="Who or what produced this">
            AI interpretation
          </span>
          <span className={`label review-${finding.review_state}`} title="Human review state">
            {reviewLabel(finding.review_state, reviews)}
          </span>
        </span>
      </header>
      <p>{finding.text}</p>
      {finding.conditions.length > 0 && (
        <p className="conditions">
          Conditions: {finding.conditions.join("; ")}
        </p>
      )}
      {finding.evidence.map((e) => (
        <figure key={`${e.version_id}:${e.char_start}`} className="evidence">
          <blockquote>{e.quote}</blockquote>
          <figcaption>
            <a href={`#/versions/${e.version_id}?at=${e.char_start}-${e.char_end}`} title="Show the quote in the document">
              {e.document_title}
            </a>
            {e.version_label ? `, version ${e.version_label}` : ""}
            {e.provision_heading ? `, ${e.provision_heading}` : ""}
            <span className="label verified" title="Code found these exact words in the document">
              {e.verification.status === "verified" ? "Quote verified" : e.verification.status}
            </span>
          </figcaption>
        </figure>
      ))}
      {reviews.map((r) => (
        <p key={r.id} className="hint">
          You {VERDICT_TEXT[r.verdict] ?? r.verdict} this{r.comment ? `: “${r.comment}”` : "."}
        </p>
      ))}
      <ReviewControls
        kind="finding"
        subjectId={finding.finding_id}
        canJudge={canJudge}
        onReviewed={(r) => setReviews((rs) => [...rs, r])}
      />
    </article>
  );
}

function reviewLabel(state: string, added: Schemas["Review"][]): string {
  const last = [...added].reverse().find((r) => r.verdict !== "comment");
  if (last) return `${VERDICT_TEXT[last.verdict]} by you`;
  return state === "unreviewed" ? "Not reviewed" : state.replace(/_/g, " ");
}
