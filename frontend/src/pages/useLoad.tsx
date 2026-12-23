// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useState } from "react";

export type Loaded<T> = { state: "loading" } | { state: "failed"; message: string } | { state: "ok"; data: T };

/** What a loader returns instead of data: the message to show. */
export class Failed {
  readonly message: string;
  constructor(message: string) {
    this.message = message;
  }
}

/** Runs `load` when `key` changes; it returns the data, or a `Failed` with the message to show. */
export function useLoad<T>(key: string, load: () => Promise<T | Failed>): Loaded<T> {
  const [result, setResult] = useState<Loaded<T>>({ state: "loading" });
  // `load` is recreated on every render; `key` alone says when to load again.
  useEffect(() => {
    let stopped = false;
    setResult({ state: "loading" });
    void load().then((r) => {
      if (stopped) return;
      if (r instanceof Failed) setResult({ state: "failed", message: r.message });
      else setResult({ state: "ok", data: r });
    });
    return () => {
      stopped = true;
    };
  }, [key]);
  return result;
}

export function Status({ loaded }: { loaded: Loaded<unknown> }) {
  if (loaded.state === "loading") return <p aria-busy="true">Loading…</p>;
  if (loaded.state === "failed")
    return (
      <p role="alert" className="error">
        {loaded.message}
      </p>
    );
  return null;
}
