/* Grade Upgradation's two questions - which achievement, and at what level - each
 * with a way out when the University's table has nothing that fits.
 *
 * Asked for on 7 October 2026: a datathon certificate for "Best Pipeline Position"
 * is none of the table's levels, and many achievements like it will come. The list
 * still comes first, because a level in it carries a published benefit; typing is
 * the last option, and what is typed reaches the Committee as typed, to decide.
 *
 * Words the Committee has accepted before - and that more than one student used -
 * sit in the list under their own heading, so the next student picks rather than
 * types. They are never mixed in with the table's levels: those carry a published
 * benefit, these only a past decision.
 */

import { useState } from "react";
import type { GradeUpRoute, LearnedLevel } from "../api/types";
import { OTHER_ROUTE } from "./gradeUp";

const TYPE_IT = "__type_it__";
/* The server keeps 80 characters of whatever is typed (matrices.MAX_TYPED_CHARS). */
const MAX_TYPED = 80;

export function RouteChoice({
  routes,
  value,
  onChange,
}: {
  routes: GradeUpRoute[];
  value: string;
  onChange: (route: string) => void;
}) {
  return (
    <label className="field">
      <span className="field__label">Achievement type</span>
      <select
        className="field__input"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">Not stated</option>
        {routes.map((route) => (
          <option key={route.value} value={route.value}>
            {route.label}
          </option>
        ))}
        <option value={OTHER_ROUTE}>Something else — describe it</option>
      </select>
    </label>
  );
}

const NOT_IN_TABLE = "Not in the University's table — the Committee decides what it earns.";

export function LevelChoice({
  levels,
  learned,
  value,
  onChange,
  describing = false,
  label = "",
}: {
  /* The table's levels for the chosen route. */
  levels: string[];
  /* Words the Committee accepted before for this route. */
  learned: LearnedLevel[];
  value: string;
  onChange: (level: string) => void;
  /* "Something else": the student's words are the whole answer, so no list. */
  describing?: boolean;
  /* The field's own label; empty where the surrounding card already names it. */
  label?: string;
}) {
  const fromLearned = learned.some((item) => item.level === value);
  const listed = levels.includes(value) || fromLearned;
  /* Typed mode is entered by choosing it, and whenever the value on record is not
     in the list - a draft reopened later must not lose the words typed into it. */
  const [typing, setTyping] = useState(false);
  const typed = describing || typing || (value !== "" && !listed);

  const control = typed ? (
    <input
      className="field__input"
      type="text"
      maxLength={MAX_TYPED}
      value={value}
      aria-label={label || (describing ? "What the achievement is" : "Level")}
      placeholder={
        describing
          ? "What is it? For example: Best Pipeline Position, AgentIQ Datathon"
          : "As the certificate says it, e.g. Best Pipeline Position"
      }
      list={describing && learned.length > 0 ? "grade-up-learned" : undefined}
      autoFocus={typing}
      onChange={(event) => onChange(event.target.value)}
    />
  ) : (
    <select
      className="field__input"
      value={value}
      aria-label={label || "Level"}
      onChange={(event) => {
        if (event.target.value === TYPE_IT) {
          setTyping(true);
          onChange("");
          return;
        }
        onChange(event.target.value);
      }}
    >
      <option value="">Choose the level</option>
      {levels.map((level) => (
        <option key={level} value={level}>
          {level}
        </option>
      ))}
      {learned.length > 0 && (
        <optgroup label="Accepted before by the Committee (not in the table)">
          {learned.map((item) => (
            <option key={item.level} value={item.level}>
              {item.level}
            </option>
          ))}
        </optgroup>
      )}
      <option value={TYPE_IT}>Other — type it</option>
    </select>
  );

  const showNote = typed || fromLearned;
  const body = (
    <>
      {control}
      {describing && learned.length > 0 && (
        <datalist id="grade-up-learned">
          {learned.map((item) => (
            <option key={item.level} value={item.level} />
          ))}
        </datalist>
      )}
      {showNote && (
        <span className="field__note">
          {NOT_IN_TABLE}
          {typed && !describing && levels.length > 0 && (
            <>
              {" "}
              <button
                className="linkish"
                type="button"
                onClick={() => {
                  setTyping(false);
                  onChange("");
                }}
              >
                Pick from the list instead
              </button>
            </>
          )}
        </span>
      )}
    </>
  );

  return label ? (
    <label className="field">
      <span className="field__label">{label}</span>
      {body}
    </label>
  ) : (
    <div className="field">{body}</div>
  );
}

/* Shown under a level read off the page that is not one of the table's own. */
export function NotInTableNote() {
  return <span className="field__note">{NOT_IN_TABLE}</span>;
}
