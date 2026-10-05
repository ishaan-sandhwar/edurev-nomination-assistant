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
import { NameGate } from "./components/NameGate";
import { Overlay } from "./components/Overlay";
import { ThemeToggle } from "./components/ThemeToggle";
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
  /* The boxes the top bar opens: a staff member's account, and what the service
     is. A student's name opens their profile instead, which the student portal
     owns because the standing in it is part of the claim being prepared. */
  const [panel, setPanel] = useState<"account" | "about" | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);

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
    setPanel(null);
    setProfileOpen(false);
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

  /* The person, not the handle: a Head of Department signed in should see their
     own name, and so should anyone looking over their shoulder at a projector.
     A student who made their own account gave no name, so their registration
     number is how they know themselves here. */
  const personName = identity.account
    ? identity.account.name || identity.account.login_id
    : identity.subjectId;
  const isStudent = identity.role === "student";
  const needsName = isStudent && identity.account !== null && !identity.account.name;

  return (
    <>
      {/* One bar. The University's own band above it used to take a second row
          on every screen for a name the crest already carries. */}
      <header className="topbar">
        <div className="topbar__inner">
          <div className="topbar__brand">
            <img className="topbar__crest" src={crest} alt="" width={28} height={28} />
            <span className="topbar__title">EDU Revolution</span>
            <span className="topbar__university">Lovely Professional University</span>
          </div>

          <div className="topbar__who">
            <span className="topbar__role">{identity.roleLabel}</span>
            {/* An Incharge holds one category and every screen below is scoped to
                it, so it sits beside the role: two tabs on two categories are
                otherwise identical. */}
            {identity.categoryLabel && (
              <span className="topbar__held">{identity.categoryLabel}</span>
            )}
            {identity.account?.is_demo && <span className="topbar__demo">Demo account</span>}
            <button
              className="topbar__person"
              type="button"
              onClick={() => (isStudent ? setProfileOpen(true) : setPanel("account"))}
              aria-haspopup="dialog"
              title={isStudent ? "Your profile and standing" : "Your account"}
            >
              <span className="topbar__avatar" aria-hidden="true">
                {initials(personName)}
              </span>
              <span className="topbar__name">{personName}</span>
            </button>
            <ThemeToggle />
            <button
              className="topbar__icon"
              type="button"
              onClick={() => setPanel("about")}
              aria-haspopup="dialog"
              aria-label="About this service"
              title="About this service"
            >
              <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
                <circle cx="10" cy="10" r="7.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                <path d="M10 9v5M10 6.2v.1" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
              </svg>
            </button>
            <button className="topbar__signout" type="button" onClick={leave}>
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="shell">
        {/* A student account with no name reaches nothing until it has one: the
            name is what reviewers compare with every certificate. */}
        {needsName && <NameGate onNamed={enter} />}
        {isStudent && !needsName && (
          <StudentPortal
            subjectId={identity.subjectId}
            example={identity.example}
            standing={identity.standing}
            profileOpen={profileOpen}
            onProfileOpen={() => setProfileOpen(true)}
            onProfileClose={() => setProfileOpen(false)}
            onSignOut={leave}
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
            subjectId={identity.subjectId}
          />
        )}
      </main>

      <Overlay
        open={panel === "account"}
        onClose={() => setPanel(null)}
        title={personName}
        subtitle={identity.account?.designation || identity.roleLabel}
        kind="drawer"
        size="sm"
        footer={
          <button className="button" type="button" onClick={leave}>
            Sign out
          </button>
        }
      >
        <dl className="facts">
          <div>
            <dt>Desk</dt>
            <dd>{identity.roleLabel}</dd>
          </div>
          {identity.categoryLabel && (
            <div>
              <dt>Category you hold</dt>
              <dd>{identity.categoryLabel}</dd>
            </div>
          )}
          {identity.account?.department && (
            <div>
              <dt>Department</dt>
              <dd>{identity.account.department}</dd>
            </div>
          )}
          {identity.account?.login_id && (
            <div>
              <dt>Login ID</dt>
              <dd>{identity.account.login_id}</dd>
            </div>
          )}
        </dl>
        {identity.account?.is_demo && (
          <p className="fineprint">
            This is a demonstration account. Anything done with it shows who could have
            done it, not who did.
          </p>
        )}
      </Overlay>

      <Overlay
        open={panel === "about"}
        onClose={() => setPanel(null)}
        title="About EDU Revolution"
        subtitle="Division of Academic Affairs, Lovely Professional University"
        size="sm"
      >
        <p className="lede">
          This service prepares a draft and records what people decide about it. It never
          approves, rejects or submits anything on its own, and it never writes to any
          University system.
        </p>
      </Overlay>
    </>
  );
}

/* "Dr. Anil Bhatia" -> "AB"; "12416912" -> "12". Titles are not initials. */
function initials(name: string): string {
  const words = name
    .replace(/^(dr|mr|mrs|ms|prof)\.?\s+/i, "")
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return "?";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[words.length - 1][0]).toUpperCase();
}
