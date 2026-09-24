/* Signing in.
 *
 * A login ID and an access code, and nothing else. Which desk you land on - and,
 * for a Category Incharge, the one category you hold - comes from the account the
 * Internal Team issued, so there is no desk to pick here and no way to pick the
 * wrong one.
 *
 * The code has a fixed shape (EDU-XXXX-XXXX). This form checks it before sending,
 * so a UMS password typed into the box by mistake never leaves the browser; the
 * server refuses it again if it somehow arrives (design rules §2, rule 5).
 *
 * The demo helper under the form lists the published demo accounts and fills the
 * two fields. It is empty on a server started with PORTAL_DEMO_ACCOUNTS=0.
 */

import { useEffect, useMemo, useState } from "react";
import crest from "../assets/lpu-crest.png";
import { ApiError, fetchDemoAccounts, logIn, normaliseAccessCode } from "../api/client";
import type { DemoAccount, RecordSource, SessionResponse } from "../api/types";
import "./SignIn.css";

const NOT_A_CODE =
  "That is not an access code. The code from the Internal Team looks like EDU-4K7P-Q9XM. " +
  "Never type your UMS password here.";

export function SignIn({ onSignedIn }: { onSignedIn: (session: SessionResponse) => void }) {
  const [loginId, setLoginId] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [demo, setDemo] = useState<DemoAccount[]>([]);
  /* Which record the portal compares stated figures with. "demo" until the
     Division grants a UMS read, and the feature list below says so. */
  const [recordSource, setRecordSource] = useState<RecordSource>("demo");

  useEffect(() => {
    const abort = new AbortController();
    fetchDemoAccounts(abort.signal)
      .then((response) => {
        setDemo(response.accounts);
        setRecordSource(response.record_source ?? "demo");
      })
      .catch(() => undefined);
    return () => abort.abort();
  }, []);

  /* There is one Incharge per category, so they get a picker of their own rather
     than a button each. */
  const quick = useMemo(() => demo.filter((item) => item.role !== "incharge"), [demo]);
  const incharges = useMemo(() => demo.filter((item) => item.role === "incharge"), [demo]);

  function fill(account: DemoAccount): void {
    setLoginId(account.login_id);
    setCode(account.access_code);
    setError(null);
  }

  async function submit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    setError(null);
    const canonical = normaliseAccessCode(code);
    if (canonical === null) {
      /* Refused here, before any request: what failed the shape is most likely a
         password, and it is not ours to send anywhere. */
      setError(NOT_A_CODE);
      return;
    }
    setPending(true);
    try {
      onSignedIn(await logIn(loginId, canonical));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not sign in.");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="signin-page">
      <div className="signin-container">
        {/* Left Hero Pane: Institutional Prestige & Policy Engine */}
        <div className="signin-hero">
          <div className="signin-hero__glow" />
          <div className="signin-hero__header">
            <div className="signin-hero__crest-wrap">
              <img className="signin-hero__crest" src={crest} alt="LPU Crest" />
              <div className="signin-hero__crest-halo" />
            </div>
            <div className="signin-hero__univ">
              <span className="signin-hero__univ-name">Lovely Professional University</span>
              <span className="signin-hero__univ-sub">Division of Academic Affairs</span>
            </div>
          </div>

          <div className="signin-hero__body">
            <div className="signin-hero__status-badge">
              <span className="status-dot pulse" />
              <span>Academic Policy Cycle 2026–27 Live</span>
            </div>

            <h1 className="signin-hero__title">
              EDU Revolution
              <span className="signin-hero__subtitle">Nomination & Merit Portal</span>
            </h1>

            <p className="signin-hero__desc">
              Turn your achievements into academic benefits: upload your certificates, and we
              read them, check them and prepare your nomination for review.
            </p>

            <div className="signin-hero__features">
              <div className="feature-item">
                <div className="feature-icon">⚡</div>
                <div className="feature-text">
                  <strong>Reads your documents</strong>
                  <span>Finds the name, photo, signature and details on your certificates for you.</span>
                </div>
              </div>
              <div className="feature-item">
                <div className="feature-icon">🔒</div>
                <div className="feature-text">
                  {recordSource === "ums" ? (
                    <>
                      <strong>Checked against UMS</strong>
                      <span>Your CGPA, attendance and year are compared with your UMS record.</span>
                    </>
                  ) : (
                    <>
                      <strong>Checked against your record</strong>
                      <span>Your CGPA, attendance and year are compared with a sample record until UMS is connected.</span>
                    </>
                  )}
                </div>
              </div>
              <div className="feature-item">
                <div className="feature-icon">🏛️</div>
                <div className="feature-text">
                  <strong>Two-step review</strong>
                  <span>The Standing Committee checks your nomination first, then the Category Incharge decides.</span>
                </div>
              </div>
            </div>
          </div>

          <div className="signin-hero__footer">
            <div className="univ-motto">
              <span className="univ-motto__text">Transforming Education, Transforming India</span>
              <span className="univ-motto__tag">Accredited by NAAC A++ Grade</span>
            </div>
          </div>
        </div>

        {/* Right Pane: signing in */}
        <div className="signin-terminal">
          <form className="signin-terminal__card" onSubmit={submit} noValidate>
            <div className="terminal-header">
              <h2 className="terminal-title">Sign in</h2>
              <p className="terminal-subtitle">
                Use the login ID and access code the Internal Team gave you. Your desk is
                set by your account.
              </p>
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="login-id-input">
                Login ID
              </label>
              <input
                id="login-id-input"
                className="terminal-input"
                value={loginId}
                onChange={(e) => setLoginId(e.target.value)}
                autoComplete="username"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="Registration number or staff ID, e.g. 12416912"
                required
              />
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="access-code-input">
                Access code
              </label>
              <input
                id="access-code-input"
                className="terminal-input terminal-input--code"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                autoComplete="off"
                autoCapitalize="characters"
                spellCheck={false}
                placeholder="EDU-XXXX-XXXX"
                required
              />
              <span className="field-hint">
                Not your UMS password. The code comes from the Internal Team.
              </span>
            </div>

            {error && (
              <div className="terminal-error" role="alert">
                {error}
              </div>
            )}

            <button
              type="submit"
              className="terminal-submit-btn"
              disabled={pending || !loginId.trim() || !code.trim()}
            >
              {pending ? (
                <span className="loading-spinner">Signing in…</span>
              ) : (
                <>
                  <span>Sign in</span>
                  <span className="btn-arrow">→</span>
                </>
              )}
            </button>

            {demo.length > 0 && (
              <section className="demo-accounts" aria-label="Demo accounts">
                <p className="demo-accounts__title">Demo accounts</p>
                <p className="demo-accounts__note">
                  Fills the form with a published demo account. Their codes are public, so
                  nothing done with them proves who did it.
                </p>
                <div className="demo-accounts__chips">
                  {quick.map((item) => (
                    <button
                      type="button"
                      key={item.login_id}
                      className="chip-btn demo-chip"
                      onClick={() => fill(item)}
                    >
                      <span className="demo-chip__name">{item.display_name}</span>
                      <span className="demo-chip__role">
                        {item.role === "committee" ? item.designation : item.role_label}
                      </span>
                    </button>
                  ))}
                </div>
                {incharges.length > 0 && (
                  <label className="demo-accounts__incharge">
                    <span className="field-label">Category Incharge</span>
                    <select
                      className="terminal-select"
                      value=""
                      onChange={(e) => {
                        const chosen = incharges.find((item) => item.login_id === e.target.value);
                        if (chosen) fill(chosen);
                      }}
                    >
                      <option value="">Choose a category…</option>
                      {incharges.map((item) => (
                        <option key={item.login_id} value={item.login_id}>
                          {item.category_label}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              </section>
            )}

            <div className="terminal-footer">
              <span className="security-icon">🔒</span>
              <span>
                This portal never asks for your UMS password and never stores one. Codes are
                issued by the Internal Team and stored in a form nobody can read back.
              </span>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
}
