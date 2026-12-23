// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
// Browsing what OpenEPI holds: sources, their documents, and each document's versions.
// The API returns only what the signed-in person may see.
import { api, detail, type Schemas } from "../api/client";
import { Failed, Status, useLoad } from "./useLoad";

const MODEL_USE: Record<string, string> = {
  allowed: "AI may read",
  local_only: "Local AI only",
  forbidden: "No AI",
};

export function SourceList() {
  const loaded = useLoad("sources", async () => {
    const { data, error } = await api.GET("/v1/sources");
    return data ?? new Failed(detail(error, "Sources could not be loaded."));
  });
  return (
    <main>
      <h1>Sources</h1>
      <Status loaded={loaded} />
      {loaded.state === "ok" &&
        (loaded.data.length === 0 ? (
          <p>No sources you can see yet. An administrator adds them through the API.</p>
        ) : (
          <ul className="rows">
            {loaded.data.map((s) => (
              <li key={s.id}>
                <a href={`#/sources/${s.id}`}>{s.name}</a>
                <span className="hint">
                  {" "}
                  {s.kind}
                  {s.owner ? `, owned by ${s.owner}` : ""}
                </span>
                <span className="label">{MODEL_USE[s.model_use] ?? s.model_use}</span>
                {s.description && <p className="hint">{s.description}</p>}
              </li>
            ))}
          </ul>
        ))}
    </main>
  );
}

export function SourceDocuments({ id }: { id: string }) {
  const loaded = useLoad(id, async () => {
    const [source, docs] = await Promise.all([
      api.GET("/v1/sources/{source_id}", { params: { path: { source_id: id } } }),
      api.GET("/v1/sources/{source_id}/documents", { params: { path: { source_id: id } } }),
    ]);
    if (!source.data || !docs.data)
      return new Failed(detail(source.error ?? docs.error, "This source could not be loaded."));
    return { source: source.data, documents: docs.data };
  });
  return (
    <main>
      <p className="crumbs">
        <a href="#/sources">Sources</a>
      </p>
      <Status loaded={loaded} />
      {loaded.state === "ok" && (
        <>
          <h1>{loaded.data.source.name}</h1>
          {loaded.data.documents.length === 0 ? (
            <p>No documents in this source yet.</p>
          ) : (
            <ul className="rows">
              {loaded.data.documents.map((d) => (
                <li key={d.id}>
                  <a href={`#/documents/${d.id}`}>{d.title}</a>
                  <span className="hint">
                    {d.external_ref ? ` ${d.external_ref}` : ""}
                    {d.current_seq ? `, version ${d.current_seq}` : ", no current version"}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </main>
  );
}

export function DocumentVersions({ id }: { id: string }) {
  const loaded = useLoad(id, async () => {
    const [doc, versions] = await Promise.all([
      api.GET("/v1/documents/{document_id}", { params: { path: { document_id: id } } }),
      api.GET("/v1/documents/{document_id}/versions", { params: { path: { document_id: id } } }),
    ]);
    if (!doc.data || !versions.data)
      return new Failed(detail(doc.error ?? versions.error, "This document could not be loaded."));
    return { doc: doc.data, versions: versions.data };
  });
  return (
    <main>
      <p className="crumbs">
        <a href="#/sources">Sources</a>
        {loaded.state === "ok" && (
          <>
            {" / "}
            <a href={`#/sources/${loaded.data.doc.source_id}`}>Source</a>
          </>
        )}
      </p>
      <Status loaded={loaded} />
      {loaded.state === "ok" && (
        <>
          <h1>{loaded.data.doc.title}</h1>
          <table>
            <thead>
              <tr>
                <th>Version</th>
                <th>In effect</th>
                <th>Status</th>
                <th>File</th>
              </tr>
            </thead>
            <tbody>
              {loaded.data.versions.map((v) => (
                <tr key={v.id}>
                  <td>
                    <a href={`#/versions/${v.id}`}>
                      {v.seq}
                      {v.version_label ? ` (${v.version_label})` : ""}
                    </a>
                  </td>
                  <td>{effective(v)}</td>
                  <td>
                    {v.status}
                    {v.parse_status !== "parsed" ? `, ${v.parse_status.replace("_", " ")}` : ""}
                  </td>
                  <td className="hint">{v.filename}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </main>
  );
}

export function effective(v: Pick<Schemas["Version"], "effective_from" | "effective_to">): string {
  if (!v.effective_from) return "dates not recorded";
  return v.effective_to ? `${v.effective_from} to ${v.effective_to}` : `from ${v.effective_from}`;
}
