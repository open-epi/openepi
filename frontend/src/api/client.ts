// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
// The only way the web app talks to OpenEPI: the public /v1 API, typed from its OpenAPI schema.
import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Assessment = Schemas["Assessment"];
export type Me = Schemas["Me"];

// The sign-in token lives in this tab only (sessionStorage): closing the tab signs you out of
// the page, and the token expires on the server regardless.
const KEY = "openepi.token";

export const session = {
  get token(): string | null {
    return sessionStorage.getItem(KEY);
  },
  set(token: string): void {
    sessionStorage.setItem(KEY, token);
  },
  clear(): void {
    sessionStorage.removeItem(KEY);
  },
};

// fetch is looked up on each call, so tests can stand in for the server.
export const api = createClient<paths>({ baseUrl: window.location.origin, fetch: (r) => globalThis.fetch(r) });

api.use({
  onRequest({ request }) {
    const token = session.token;
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
});

/** The API's error text, for showing to the person. */
export function detail(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d) && d.length > 0) {
    return d.map((e: { msg?: string }) => e.msg ?? "").filter(Boolean).join("; ") || fallback;
  }
  return fallback;
}
