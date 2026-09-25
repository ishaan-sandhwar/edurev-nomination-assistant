/* The shell: which portal you are in, and getting out of it.
 *
 * Routing is by role rather than by URL. A committee member cannot reach the
 * student portal by editing the hash, because the role comes from the session the
 * server issued and every route re-checks it there. The hash is used only for
 * where inside a portal you are.
 *
 * The session is confirmed with the server on load rather than trusted from
 * storage. A token left over from a restarted backend is not a session, and
 * discovering that at the first click — halfway through a demo — is worse than
 * discovering it on the first paint.
 */

import { useCallback, useEffect, useState } from "react";
import crest from "./assets/lpu-crest.png";
import { SESSION_ENDED, readToken, signOut, whoAmI } from "./api/client";
import type {
  Identity as StudentDetails,
  ProfileIn,
  Role,
  SessionAccount,
  SessionResponse,
} from "./api/types";
import { AdminPortal } from "./portals/AdminPortal";
import { AnalyticsPortal } from "./portals/Analytics";
import { ReviewPortal } from "./portals/ReviewPortal";
import { SignIn } from "./portals/SignIn";
import { StudentPortal } from "./portals/StudentPortal";
import "./App.css";
import "./portals/Portal.css";

interface Identity {
  role: Role;
  roleLabel: string;
  subjectId: string;
  /* The person behind the session, from the account the Internal Team issued.
     Null only for a session opened through the developer door. */
  account: SessionAccount | null;
  /* Set only for a Category Incharge; null for every other role. */
  categoryLabel: string | null;
  /* The worked example the server holds for this handle, passed straight through
     to the student form so nobody starts a demonstration by typing their own name.
     Absent for a handle with no fixture, which is the production path. */
  example?: StudentDetails;
  /* The standing held against the same handle - CGPA, attendance, term. Passed
     through the same way and absent for the same reason: no fixture, blank form. */
  standing?: ProfileIn;
}

export default function App() {
  const [identity, setIdentity] = useState<Identity | null>(null);
  /* There is only something to check when a token exists, and that is knowable
     during the first render. Deriving it here rather than correcting it inside
     the effect saves a render and, more usefully, means the sign-in screen never
     flashes a "checking your session" line at someone who has no session. */
  const [checking, setChecking] = useState(() => Boolean(readToken()));
  /* Why the last session ended, in the server's words - signed in somewhere else,
     or expired - for the sign-in screen to say. Cleared by the next sign-in. */
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!readToken()) return;
    const controller = new AbortController();
    whoAmI(controller.signal)
      .then((who) =>
        setIdentity({
          role: who.role,
          roleLabel: who.role_label,
          subjectId: who.subject_id,
          account: who.account ?? null,
          categoryLabel: who.category_label,
          example: who.example_identity,
          standing: who.example_standing,
        }),
      )
      .catch(() => setIdentity(null))
      .finally(() => setChecking(false));
    return () => controller.abort();
  }, []);

  /* A session can end while the tab is open: idle past its limit, past its
     absolute lifetime, signed out by the Internal Team, or replaced by a sign-in
     to the same account somewhere else. The client clears the token when the
     server says so and raises this with the server's sentence; the screen goes
     back to the sign-in form, saying why, rather than showing panels it can no
     longer refresh. */
  useEffect(() => {
    const ended = (event: Event) => {
      setIdentity(null);
      setNotice(
        event instanceof CustomEvent && typeof event.detail === "string" ? event.detail : null,
      );
    };
    window.addEventListener(SESSION_ENDED, ended);
    return () => window.removeEventListener(SESSION_ENDED, ended);
  }, []);

  const enter = useCallback((session: SessionResponse) => {
    setNotice(null);
    setIdentity({
      role: session.role,
      roleLabel: session.role_label,
      subjectId: session.subject_id,
      account: session.account ?? null,
      categoryLabel: session.category_label,
      example: session.example_identity,
      standing: session.example_standing,
    });
  }, []);

  const leave = useCallback(async () => {
    await signOut();
    setNotice(null);
    setIdentity(null);
    window.location.hash = "";
  }, []);

  if (checking) {
    return (
      <main className="shell">
        <p className="fineprint">Checking your session…</p>
      </main>
    );
  }

  if (!identity) return <SignIn onSignedIn={enter} notice={notice} />;

  return (
    <>
      {/* Two bands, the way the University's own portal is built: the institution
          identifies itself in the first, and the service and the person signed
          into it sit in the second. A student arriving here from UMS should not
          have to work out whether they are still inside the University. */}
      <header className="masthead">
        <div className="masthead__brand">
          <img className="masthead__crest" src={crest} alt="" width={38} height={38} />
          <span className="masthead__university">
            <b>Lovely Professional University</b>
            <i>Transforming Education, Transforming India</i>
          </span>
        </div>
        <div className="masthead__bar">
          <div className="masthead__service">
            <span className="masthead__title">EDU Revolution</span>
            <span className="masthead__division">Division of Academic Affairs</span>
          </div>
          <div className="masthead__who">
            <span className="masthead__role">{identity.roleLabel}</span>
            {/* An Incharge holds one category and every screen below is scoped to
                it, so it belongs beside the role rather than only in the queue
                note - two tabs on two categories are otherwise identical here. */}
            {identity.categoryLabel && (
              <span className="masthead__held">{identity.categoryLabel}</span>
            )}
            {/* The person, not the handle: a Head of Department signed in should
                see their own name and designation, and so should anyone looking
                over their shoulder at a projector. The handle is what the logs
                keep, and it stays out of sight here. */}
            <span className="masthead__id">
              {identity.account
                ? identity.role === "committee" || identity.role === "hos" || identity.role === "cos"
                  ? `${identity.account.name} · ${identity.account.designation}`
                  : /* A student who made their own account gave no name: their
                       registration number is how they know themselves here. */
                    identity.account.name || identity.account.login_id
                : identity.subjectId}
            </span>
            {identity.account?.is_demo && <span className="masthead__demo">demo account</span>}
            <button className="button button--quiet" type="button" onClick={leave}>
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="shell">
        {identity.role === "student" && (
          <StudentPortal
            subjectId={identity.subjectId}
            example={identity.example}
            standing={identity.standing}
          />
        )}
        {identity.role === "admin" && <AdminPortal subjectId={identity.subjectId} />}
        {/* The Head of School and the Coordinator of School read the analytics
            across every department; the server settles that reach from the session. */}
        {(identity.role === "hos" || identity.role === "cos") && <AnalyticsPortal />}
        {(identity.role === "committee" || identity.role === "incharge") && (
          <ReviewPortal
            role={identity.role}
            isHod={identity.account?.designation === "Head of Department"}
          />
        )}
      </main>

      <footer className="footer">
        This service prepares a draft and records what people decide about it. It never
        approves, rejects or submits anything on its own, and it never writes to any
        University system.
      </footer>
    </>
  );
}
