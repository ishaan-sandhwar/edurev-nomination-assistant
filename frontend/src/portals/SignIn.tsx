/* Choosing which portal you are in.
 *
 * There is no password field, and that is not an omission. design rules §2,
 * rule 5 forbids the system from ever collecting a UMS credential, and the most
 * reliable way to keep a student from typing their real University password into
 * a project portal is to give them nowhere to type it. What the session does
 * provide is the control §5 actually asks for: a token the server checks on every
 * route, so a reviewer cannot reach a student's draft by editing a URL.
 *
 * The identifier is pseudonymous by contract. It is a handle for talking about a
 * packet, not a claim about who anyone is.
 */

import { useState } from "react";
import crest from "../assets/lpu-crest.png";
import { ApiError, signIn } from "../api/client";
import type { Role, SessionResponse } from "../api/types";

const ROLES: { id: Role; name: string; blurb: string; suggested: string }[] = [
  {
    id: "student",
    name: "Student",
    blurb: "Prepare a nomination, attach evidence, and submit it for review.",
    suggested: "anon-0417",
  },
  {
    id: "committee",
    name: "Standing Committee",
    blurb: "Review what students submit. What you pass on goes to the Head of School.",
    suggested: "sc-01",
  },
  {
    id: "hod",
    name: "Head of School",
    blurb: "Decide on what the Standing Committee has passed on.",
    suggested: "hod-01",
  },
  {
    id: "admin",
    name: "Internal Team",
    blurb:
      "Maintain the benefit catalogue: what each category offers, and on what criteria.",
    suggested: "team-01",
  },
];

export function SignIn({ onSignedIn }: { onSignedIn: (session: SessionResponse) => void }) {
  const [role, setRole] = useState<Role>("student");
  const [subjectId, setSubjectId] = useState("anon-0417");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const chosen = ROLES.find((item) => item.id === role);

  function choose(next: Role): void {
    setRole(next);
    setSubjectId(ROLES.find((item) => item.id === next)?.suggested ?? "");
  }

  async function submit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      onSignedIn(await signIn(role, subjectId.trim() || "anon-0000"));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not open a session.");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="signin">
      <form className="signin__card" onSubmit={submit}>
        <img className="signin__crest" src={crest} alt="Lovely Professional University" />
        <p className="eyebrow">Division of Academic Affairs</p>
        <h1 className="signin__title">EDU Revolution nomination assistant</h1>
        <p className="signin__lede">
          Choose the portal you are working in. This prepares nominations and records
          decisions; it does not make them.
        </p>

        <fieldset className="signin__roles">
          <legend className="field__label">I am signing in as</legend>
          {ROLES.map((item) => (
            <label
              key={item.id}
              className={`rolecard ${role === item.id ? "rolecard--on" : ""}`}
            >
              <input
                type="radio"
                name="role"
                value={item.id}
                checked={role === item.id}
                onChange={() => choose(item.id)}
              />
              <span className="rolecard__name">{item.name}</span>
              <span className="rolecard__blurb">{item.blurb}</span>
            </label>
          ))}
        </fieldset>

        <label className="field">
          <span className="field__label">Reference</span>
          <input
            className="field__input"
            value={subjectId}
            onChange={(event) => setSubjectId(event.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
          <span className="field__note">
            A pseudonymous handle, not a registration number. {chosen?.name} sessions
            see only what that role is entitled to.
          </span>
        </label>

        {error && <p className="notice notice--gap">{error}</p>}

        <button className="button button--primary" type="submit" disabled={pending}>
          {pending ? "Opening…" : `Enter the ${chosen?.name} portal`}
        </button>

        <p className="signin__disclaim">
          No University password is asked for here and none is stored. This system
          never signs in to UMS and never writes to it.
        </p>
      </form>
    </div>
  );
}
