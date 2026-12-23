// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
// A piece of evidence: the exact quote in its context, where it comes from, and a check that
// can be run again at any time against the stored document.
import { useState } from "react";
import { api, detail, type Schemas } from "../api/client";
import { effective } from "./Sources";
import { Failed, Status, useLoad } from "./useLoad";

const STATUS: Record<string, string> = {
  verified: "Verified: the quote is in the unaltered document at the recorded place, and that version was in effect",
  quote_mismatch: "The quote no longer matches the text at the recorded place",
  text_altered: "The stored text has changed since the quote was taken",
  source_altered: "The stored file has changed since it was ingested",
  source_missing: "The stored file is missing",
  not_in_effect: "The quote matches, but that version was not in effect on the date checked",
  effective_unknown: "The quote matches, but the version's effective dates are not recorded",
};

export function EvidenceView({ id }: { id: string }) {
  const loaded = useLoad(id, async () => {
    const { data, error } = await api.GET("/v1/evidence/{evidence_id}", {
      params: { path: { evidence_id: id }, query: { context: 400 } },
    });
    return data ?? new Failed(detail(error, "This evidence could not be loaded."));
  });
  const [check, setCheck] = useState<Schemas["VerificationOut"] | null>(null);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  async function verify() {
    setChecking(true);
    setCheckError(null);
    const { data, error } = await api.GET("/v1/evidence/{evidence_id}/verify", {
      params: { path: { evidence_id: id } },
    });
    setChecking(false);
    if (data) setCheck(data);
    else setCheckError(detail(error, "The check could not be run."));
  }

  return (
    <main>
      <Status loaded={loaded} />
      {loaded.state === "ok" && (
        <>
          <h1>Evidence</h1>
          <figure className="evidence">
            <blockquote>
              {loaded.data.context_before && <span className="context">…{loaded.data.context_before}</span>}
              <mark>{loaded.data.quote}</mark>
              {loaded.data.context_after && <span className="context">{loaded.data.context_after}…</span>}
            </blockquote>
            <figcaption>
              <a href={`#/versions/${loaded.data.version_id}?at=${loaded.data.char_start}-${loaded.data.char_end}`}>
                {loaded.data.document_title}
              </a>
              {loaded.data.external_ref ? ` (${loaded.data.external_ref})` : ""}, version {loaded.data.seq}
              {loaded.data.version_label ? ` (${loaded.data.version_label})` : ""}
              {loaded.data.provision_heading ? `, ${loaded.data.provision_heading}` : ""}
              {loaded.data.page ? `, page ${loaded.data.page}` : ""}
            </figcaption>
          </figure>
          <dl className="facts">
            <dt>In effect</dt>
            <dd>{effective(loaded.data)}</dd>
            <dt>Characters</dt>
            <dd>
              {loaded.data.char_start} to {loaded.data.char_end}
            </dd>
            <dt>Quote fingerprint (SHA-256)</dt>
            <dd className="mono">{loaded.data.quote_sha256}</dd>
            <dt>Recorded</dt>
            <dd>
              {new Date(loaded.data.created_at).toLocaleString()} by {loaded.data.actor_type}
            </dd>
          </dl>
          <button type="button" onClick={() => void verify()} disabled={checking}>
            {checking ? "Checking…" : "Check it again now"}
          </button>
          {checkError && (
            <p role="alert" className="error">
              {checkError}
            </p>
          )}
          {check && (
            <section aria-label="Verification" className={`check ${check.status === "verified" ? "ok" : "bad"}`}>
              <h2>{STATUS[check.status] ?? check.status}</h2>
              <ul>
                <li>Quote matches the text: {yes(check.quote_matches_span)}</li>
                <li>Text unchanged: {yes(check.text_hash_matches)}</li>
                <li>Stored file unchanged: {yes(check.source_hash_matches)}</li>
                <li>In effect{check.as_of ? ` on ${check.as_of}` : ""}: {yes(check.in_effect)}</li>
              </ul>
              {check.details.length > 0 && <p className="hint">{check.details.join(" ")}</p>}
              <p className="hint">
                Checked {new Date(check.verified_at).toLocaleString()}. A verified quote shows the words are really
                there; it does not show that a conclusion drawn from them is right.
              </p>
            </section>
          )}
        </>
      )}
    </main>
  );
}

function yes(v: boolean | null): string {
  return v === null ? "not checked" : v ? "yes" : "no";
}
