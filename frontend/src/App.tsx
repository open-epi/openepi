// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import { useCallback, useEffect, useState } from "react";
import { type Me, api, session } from "./api/client";
import { Ask } from "./pages/Ask";
import { AssessmentView } from "./pages/AssessmentView";
import { EvidenceView } from "./pages/EvidenceView";
import { ReviewQueue } from "./pages/ReviewQueue";
import { SignIn } from "./pages/SignIn";
import { DocumentVersions, SourceDocuments, SourceList } from "./pages/Sources";
import { type Span, VersionView } from "./pages/VersionView";

// Routes live in the URL fragment, so a static file server needs no rewrite rules.
export type Route =
  | { page: "ask" }
  | { page: "assessment"; id: string }
  | { page: "sources" }
  | { page: "source"; id: string }
  | { page: "document"; id: string }
  | { page: "version"; id: string; at?: Span }
  | { page: "evidence"; id: string }
  | { page: "reviews" };

const UUID = "([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})";

export function parse(hash: string): Route {
  let m: RegExpExecArray | null;
  if ((m = new RegExp(`^#/assessments/${UUID}$`).exec(hash))) return { page: "assessment", id: m[1] };
  if (hash === "#/sources") return { page: "sources" };
  if (hash === "#/reviews") return { page: "reviews" };
  if ((m = new RegExp(`^#/sources/${UUID}$`).exec(hash))) return { page: "source", id: m[1] };
  if ((m = new RegExp(`^#/documents/${UUID}$`).exec(hash))) return { page: "document", id: m[1] };
  if ((m = new RegExp(`^#/evidence/${UUID}$`).exec(hash))) return { page: "evidence", id: m[1] };
  if ((m = new RegExp(`^#/versions/${UUID}(?:\\?at=(\\d+)-(\\d+))?$`).exec(hash))) {
    const at = m[2] ? { start: Number(m[2]), end: Number(m[3]) } : undefined;
    return { page: "version", id: m[1], at: at && at.end > at.start ? at : undefined };
  }
  return { page: "ask" };
}

function Page({ route, roles }: { route: Route; roles: string[] }) {
  switch (route.page) {
    case "assessment":
      return <AssessmentView id={route.id} roles={roles} />;
    case "sources":
      return <SourceList />;
    case "source":
      return <SourceDocuments id={route.id} />;
    case "document":
      return <DocumentVersions id={route.id} />;
    case "version":
      return <VersionView id={route.id} at={route.at} />;
    case "evidence":
      return <EvidenceView id={route.id} />;
    case "reviews":
      return <ReviewQueue roles={roles} />;
    default:
      return <Ask onAsked={(id) => (window.location.hash = `#/assessments/${id}`)} />;
  }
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
        <a href="#/">Ask</a>
        <a href="#/sources">Sources</a>
        <a href="#/reviews">Review</a>
        <span className="who">
          Signed in as <strong>{me.handle}</strong>
        </span>
        <button type="button" className="link" onClick={() => void signOut()}>
          Sign out
        </button>
      </nav>
      <Page route={route} roles={me.roles} />
    </>
  );
}
