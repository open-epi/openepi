// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { type FormEvent, useState } from "react";
import { api, detail, session } from "../api/client";

export function SignIn({ onSignedIn }: { onSignedIn: () => void }) {
  const [org, setOrg] = useState("");
  const [handle, setHandle] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const { data, error: failed } = await api.POST("/v1/auth/sign-in", {
      body: { org: org.trim(), handle: handle.trim(), password },
    });
    setBusy(false);
    setPassword("");
    if (data) {
      session.set(data.token);
      onSignedIn();
    } else {
      setError(detail(failed, "Sign-in failed. Try again."));
    }
  }

  return (
    <main className="narrow">
      <h1>Sign in to OpenEPI</h1>
      <form onSubmit={submit} aria-label="Sign in">
        <label>
          Organization
          <input value={org} onChange={(e) => setOrg(e.target.value)} autoComplete="organization" required />
        </label>
        <label>
          Handle
          <input value={handle} onChange={(e) => setHandle(e.target.value)} autoComplete="username" required />
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            required
          />
        </label>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
