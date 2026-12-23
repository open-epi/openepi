// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useCallback, useEffect, useState } from "react";
import { type Me, api, session } from "./api/client";
import { Ask } from "./pages/Ask";
import { AssessmentView } from "./pages/AssessmentView";
import { SignIn } from "./pages/SignIn";

// Routes live in the URL fragment, so a static file server needs no rewrite rules.
type Route = { page: "ask" } | { page: "assessment"; id: string };

function parse(hash: string): Route {
  const match = /^#\/assessments\/([0-9a-f-]{36})$/.exec(hash);
  return match ? { page: "assessment", id: match[1] } : { page: "ask" };
}

export function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const [route, setRoute] = useState<Route>(() => parse(window.location.hash));

  const loadMe = useCallback(async () => {
    if (!session.token) {
      setMe(null);
      setChecked(true);
      return;
    }
    const { data } = await api.GET("/v1/me");
    if (!data) session.clear(); // expired or revoked
    setMe(data ?? null);
    setChecked(true);
  }, []);

  useEffect(() => {
    void loadMe();
    const onHash = () => setRoute(parse(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [loadMe]);

  async function signOut() {
    await api.POST("/v1/auth/sign-out");
    session.clear();
    setMe(null);
    window.location.hash = "";
  }

  if (!checked) return <main aria-busy="true">Loading…</main>;
  if (!me) return <SignIn onSignedIn={() => void loadMe()} />;
  return (
    <>
      <nav className="top">
        <a href="#/" className="brand">
          OpenEPI
        </a>
        <span className="who">
          Signed in as <strong>{me.handle}</strong>
        </span>
        <button type="button" className="link" onClick={() => void signOut()}>
          Sign out
        </button>
      </nav>
      {route.page === "assessment" ? (
        <AssessmentView id={route.id} />
      ) : (
        <Ask onAsked={(id) => (window.location.hash = `#/assessments/${id}`)} />
      )}
    </>
  );
}
