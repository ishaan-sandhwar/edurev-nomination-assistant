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
 *
 * The roles are drawn as stations on the approval path rather than as a list,
 * because the order between them is the fact a first-time student most needs and
 * is least likely to have been told. Picking a station lights the rail below it:
 * that is where what you touch goes next.
 *
 * Two desks, not three. Heads of School and of Department sit on the Standing
 * Committee rather than after it, so the desk that follows the Committee is the
 * Category Incharge - and there is one per category. An Incharge therefore picks
 * which category they are holding here, at the door, because that choice is the
 * scope of everything they will then be able to see.
 */

import { useEffect, useState } from "react";
import crest from "../assets/lpu-crest.png";
import { ApiError, fetchCategories, signIn } from "../api/client";
import type { CategoryOption, Role, SessionResponse } from "../api/types";
import "./SignIn.css";

interface Station {
  id: Role;
  name: string;
  blurb: string;
  suggested: string;
  /* Where a packet this role has touched travels next, in that role's own terms.
     Shown one at a time, under the rail. */
  onward: string;
}

/* In order. The index is the position on the path, and the lit segment is derived
   from it, so re-ordering this array re-orders the diagram and nothing else. */
const PATH: Station[] = [
  {
    id: "student",
    name: "Student",
    blurb: "Prepare a nomination and attach its evidence.",
    suggested: "anon-0417",
    onward:
      "What you submit goes to the Standing Committee, and then to the Category Incharge for its category.",
  },
  {
    id: "committee",
    name: "Standing Committee",
    blurb: "First review of what students submit.",
    suggested: "sc-01",
    onward: "What you pass on goes to the Category Incharge who holds that category.",
  },
  {
    id: "incharge",
    name: "Category Incharge",
    blurb: "Final decision, for one category.",
    suggested: "incharge-01",
    onward:
      "What you accept is yours to hand to the department that acts on it - Examination for a grade, Attendance for a bonus.",
  },
];

const ASIDE: Station = {
  id: "admin",
  name: "Internal Team",
  blurb: "Maintains the benefit catalogue every desk reads.",
  suggested: "team-01",
  onward: "You sit off the path. What you publish is what every desk on it reads.",
};

const ROLES: Station[] = [...PATH, ASIDE];

export function SignIn({ onSignedIn }: { onSignedIn: (session: SessionResponse) => void }) {
  const [role, setRole] = useState<Role>("student");
  const [subjectId, setSubjectId] = useState("anon-0417");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [categories, setCategories] = useState<CategoryOption[]>([]);
  const [held, setHeld] = useState("");

  /* The categories come from the server rather than a list in this file, so the
     one an Incharge can hold is by construction one the engine knows about. The
     route needs no session, which is what makes it reachable from this screen. */
  useEffect(() => {
    const abort = new AbortController();
    fetchCategories(abort.signal)
      .then((response) => {
        const all = [...response.documented, ...response.criteria_pending];
        setCategories(all);
        setHeld((current) => current || all[0]?.value || "");
      })
      /* A failed fetch leaves the select empty and the button disabled with a
         reason, rather than signing someone in to hold nothing. */
      .catch(() => undefined);
    return () => abort.abort();
  }, []);

  const chosen = ROLES.find((item) => item.id === role) ?? ASIDE;
  /* -1 for a role that is not on the path, which leaves the rail unlit. */
  const here = PATH.findIndex((item) => item.id === role);

  function choose(next: Role): void {
    setRole(next);
    setSubjectId(ROLES.find((item) => item.id === next)?.suggested ?? "");
  }

  function stationClass(index: number): string {
    if (index === here) return "station station--pick station--here";
    if (here >= 0 && index > here) return "station station--pick station--ahead";
    return "station station--pick";
  }

  async function submit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      onSignedIn(
        await signIn(role, subjectId.trim() || "anon-0000", role === "incharge" ? held : undefined),
      );
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not open a session.");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="signin">
      <form className="signin__card" onSubmit={submit}>
        <div className="signin__brand">
          <img className="signin__crest" src={crest} alt="" width={44} height={44} />
          <span className="signin__university">
            <b>Lovely Professional University</b>
            <span>Division of Academic Affairs</span>
          </span>
        </div>

        <h1 className="signin__title">
          EDU Revolution
          <span className="signin__kind">nomination assistant</span>
        </h1>
        <p className="signin__lede">
          A nomination crosses two desks before it becomes a benefit: the Standing
          Committee, then the Incharge for its category. This system prepares what
          those desks read. It decides nothing.
        </p>

        <fieldset className="path">
          <legend className="path__legend">Where you sit</legend>

          <div className="path__rail">
            {PATH.map((item, index) => (
              <label key={item.id} className={stationClass(index)}>
                <input
                  type="radio"
                  name="role"
                  value={item.id}
                  checked={role === item.id}
                  onChange={() => choose(item.id)}
                />
                <span className="station__name">{item.name}</span>
                <span className="station__blurb">{item.blurb}</span>
              </label>
            ))}

          </div>

          <p className="path__onward">{chosen.onward}</p>

          {/* Only an Incharge holds a category, so only an Incharge is asked. The
              server refuses the session if this is wrong in either direction, so
              this select is the convenience and that refusal is the control. */}
          {role === "incharge" && (
            <label className="field path__held">
              <span className="field__label">Category you hold</span>
              <select
                className="field__input"
                value={held}
                onChange={(event) => setHeld(event.target.value)}
              >
                {categories.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
              <span className="field__note">
                One Incharge per category. This session sees nominations in this
                category only - another category belongs to another Incharge.
              </span>
            </label>
          )}

          <div className="path__aside">
            <span className="path__asidelabel">Off the path</span>
            <label
              className={`station station--pick ${role === ASIDE.id ? "station--here" : ""}`}
            >
              <input
                type="radio"
                name="role"
                value={ASIDE.id}
                checked={role === ASIDE.id}
                onChange={() => choose(ASIDE.id)}
              />
              <span className="station__name">{ASIDE.name}</span>
              <span className="station__blurb">{ASIDE.blurb}</span>
            </label>
          </div>
        </fieldset>

        <div className="signin__entry">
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
              A pseudonymous handle, not a registration number. This session sees only
              what the {chosen.name} role is entitled to.
            </span>
          </label>

          {error && <p className="notice notice--gap">{error}</p>}

          <button
            className="button button--primary signin__go"
            type="submit"
            disabled={pending || (role === "incharge" && !held)}
          >
            {pending ? "Opening…" : `Enter the ${chosen.name} portal`}
          </button>

          {role === "incharge" && !held && (
            <p className="notice notice--gap">
              The category list has not loaded, so there is nothing to hold yet. An
              Incharge session without a category has no queue to show.
            </p>
          )}
        </div>

        <p className="signin__disclaim">
          No University password is asked for here and none is stored. This system
          never signs in to UMS and never writes to it.
        </p>
      </form>
    </div>
  );
}
