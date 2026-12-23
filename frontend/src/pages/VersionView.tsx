// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
// One version's text, divided into its provisions. A span (`at`) is highlighted and scrolled
// into view, which is how a quote is shown in its place in the document.
import { useEffect, useRef } from "react";
import { api, detail, type Schemas } from "../api/client";
import { effective } from "./Sources";
import { Failed, Status, useLoad } from "./useLoad";

type Provision = Schemas["Provision"];
export type Span = { start: number; end: number };

const MAX_TEXT = 200_000;

export function VersionView({ id, at }: { id: string; at?: Span }) {
  const loaded = useLoad(id, async () => {
    const path = { version_id: id };
    const [version, provisions, text] = await Promise.all([
      api.GET("/v1/document-versions/{version_id}", { params: { path } }),
      api.GET("/v1/document-versions/{version_id}/provisions", { params: { path } }),
      api.GET("/v1/document-versions/{version_id}/text", { params: { path, query: { end: MAX_TEXT } } }),
    ]);
    if (!version.data || !provisions.data || !text.data)
      return new Failed(detail(version.error ?? provisions.error ?? text.error, "This version could not be loaded."));
    const doc = await api.GET("/v1/documents/{document_id}", {
      params: { path: { document_id: version.data.document_id } },
    });
    return { version: version.data, provisions: provisions.data, text: text.data.text, title: doc.data?.title };
  });

  const mark = useRef<HTMLElement>(null);
  useEffect(() => {
    mark.current?.scrollIntoView?.({ block: "center" });
  }, [loaded.state]);

  return (
    <main>
      <Status loaded={loaded} />
      {loaded.state === "ok" && (
        <>
          <p className="crumbs">
            <a href="#/sources">Sources</a> / <a href={`#/documents/${loaded.data.version.document_id}`}>Versions</a>
          </p>
          <h1>{loaded.data.title ?? "Document"}</h1>
          <p className="hint">
            Version {loaded.data.version.seq}
            {loaded.data.version.version_label ? ` (${loaded.data.version.version_label})` : ""},{" "}
            {effective(loaded.data.version)}, {loaded.data.version.status}
          </p>
          {loaded.data.version.parse_status !== "parsed" ? (
            <p>This version has not been parsed ({loaded.data.version.parse_status.replace("_", " ")}).</p>
          ) : (
            <div className="document">
              {segments(loaded.data.provisions, loaded.data.text.length).map(({ provision, start, end }) => (
                <section key={provision?.id ?? "preamble"} className={`provision level-${provision?.level ?? 0}`}>
                  {provision && (
                    <h2 className="provision-heading">
                      {title(provision)}
                      {provision.injection_suspected && (
                        <span className="label warn" title="This text reads like an instruction to an AI">
                          Possible instruction to AI
                        </span>
                      )}
                    </h2>
                  )}
                  <Highlighted
                    text={loaded.data.text}
                    start={provision ? skipHeading(loaded.data.text, start, end, provision.heading) : start}
                    end={end}
                    at={at}
                    markRef={mark}
                  />
                </section>
              ))}
              {loaded.data.text.length >= MAX_TEXT && <p className="hint">Only the first 200,000 characters are shown.</p>}
            </div>
          )}
        </>
      )}
    </main>
  );
}

/** Splits the text at each provision's start, so each piece is shown once under its own heading. */
export function segments(provisions: Provision[], length: number) {
  const sorted = [...provisions].sort((a, b) => a.char_start - b.char_start || a.level - b.level);
  const out: { provision: Provision | null; start: number; end: number }[] = [];
  const first = sorted[0]?.char_start ?? length;
  if (first > 0) out.push({ provision: null, start: 0, end: first });
  sorted.forEach((p, i) => {
    const end = Math.min(sorted[i + 1]?.char_start ?? length, length);
    out.push({ provision: p, start: Math.min(p.char_start, length), end: Math.max(end, Math.min(p.char_start, length)) });
  });
  return out;
}

function title(p: Provision): string {
  return p.label && !p.heading.startsWith(p.label) ? `${p.label} ${p.heading}` : p.heading;
}

/** Where the provision's text starts once its heading line, shown above it, is left out. */
export function skipHeading(text: string, start: number, end: number, heading: string): number {
  let i = start;
  while (i < end && /\s/.test(text[i])) i++;
  const lineEnd = text.indexOf("\n", i);
  const stop = lineEnd === -1 || lineEnd > end ? end : lineEnd;
  return heading && text.slice(i, stop).trimEnd().endsWith(heading) ? stop : start;
}

function Highlighted({
  text,
  start,
  end,
  at,
  markRef,
}: {
  text: string;
  start: number;
  end: number;
  at?: Span;
  markRef: React.RefObject<HTMLElement | null>;
}) {
  const raw = text.slice(start, end);
  const body = raw.trimStart();
  const offset = start + (raw.length - body.length); // text index of body[0]
  if (!at || at.end <= offset || at.start >= end) return body ? <p className="text">{body}</p> : null;
  const a = Math.max(at.start, offset) - offset;
  const b = Math.min(at.end, end) - offset;
  const first = at.start >= offset;
  return (
    <p className="text">
      {body.slice(0, a)}
      <mark ref={first ? markRef : undefined}>{body.slice(a, b)}</mark>
      {body.slice(b)}
    </p>
  );
}
