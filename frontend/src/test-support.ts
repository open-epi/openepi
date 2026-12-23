// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { vi } from "vitest";

type Reply = { status: number; body: unknown };

/** Answers fetch calls in order and records each request. */
export function serve(...replies: Reply[]) {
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

/** Answers fetch calls by method and path ("GET /v1/sources"); anything else is a 404. */
export function route(table: Record<string, unknown>) {
  const seen: Request[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      seen.push(input);
      const key = `${input.method} ${new URL(input.url).pathname}`;
      const found = key in table;
      return new Response(JSON.stringify(found ? table[key] : { detail: "not found" }), {
        status: found ? 200 : 404,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return seen;
}
