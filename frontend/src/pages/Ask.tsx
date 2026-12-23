// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { type FormEvent, useState } from "react";
import { api, detail } from "../api/client";

export function Ask({ onAsked }: { onAsked: (assessmentId: string) => void }) {
  const [question, setQuestion] = useState("");
  const [situation, setSituation] = useState("");
  const [asOf, setAsOf] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const { data, error: failed } = await api.POST("/v1/assessments", {
      body: { question: question.trim(), situation: situation.trim() || null, as_of: asOf || null },
    });
    setBusy(false);
    if (data) onAsked(data.assessment_id);
    else setError(detail(failed, "The question could not be sent."));
  }

  return (
    <main>
      <h1>Ask about your policies</h1>
      <p className="hint">
        OpenEPI finds the policy text that bears on your question, among the documents you are allowed to see,
        and shows the exact words it relies on. It does not make decisions.
      </p>
      <form onSubmit={submit} aria-label="Ask">
        <label>
          Question
          <textarea value={question} onChange={(e) => setQuestion(e.target.value)} rows={2} maxLength={2000} required />
        </label>
        <label>
          Situation <span className="optional">(optional: the facts of your case)</span>
          <textarea value={situation} onChange={(e) => setSituation(e.target.value)} rows={4} maxLength={8000} />
        </label>
        <label className="inline">
          Policies in effect on <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          <span className="optional">(today if empty)</span>
        </label>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy || !question.trim()}>
          {busy ? "Sending…" : "Ask"}
        </button>
      </form>
    </main>
  );
}
