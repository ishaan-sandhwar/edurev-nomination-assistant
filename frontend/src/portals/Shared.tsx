/* Pieces both portals draw.
 *
 * The stage badge is shape-and-word first, colour second, for the same reason the
 * eligibility glyphs are: a stage has to be readable in a screenshot pasted into
 * an email, on a projector, and by someone who does not distinguish red from
 * green. The word is always present; the colour only reinforces it.
 */

import { useState } from "react";
import type { CommitteePass, HistoryEntry, Stage } from "../api/types";
import { STAGE_SIGN } from "../components/chartKit";

/* The API sends ISO timestamps and nobody reads a "T", let alone a "+00:00".
   Three screens were formatting them by hand and getting three different
   answers; the queue's version wrapped onto a second line in a 14rem column,
   which is how a reviewer ends up reading a timezone offset instead of a date.

   Two shapes, because two questions are being asked. A catalogue entry wants
   the day it changed; a queue row wants the moment, because a reviewer sorting
   through this morning's submissions needs to tell them apart. */
export function whenDay(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export function whenMoment(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return `${parsed.toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
  })}, ${parsed.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
  })}`;
}

const STAGE_TONE: Record<Stage, string> = {
  draft: "pending",
  committee_review: "unknown",
  incharge_review: "unknown",
  accepted: "met",
  returned: "gap",
  rejected: "gap",
  on_hold: "unknown",
};

export function StageBadge({ stage, label }: { stage: Stage; label: string }) {
  return (
    <span className={`chip chip--${STAGE_TONE[stage]}`}>
      <span className="chip__sign" aria-hidden="true">
        {STAGE_SIGN[stage]}
      </span>
      {label}
    </span>
  );
}

/* Append-only, and shown that way: oldest first, nothing collapsible, no edit.
   A decision that could be quietly rewritten afterwards would not be a record. */
/* The moves shown before "Show all": the latest few are what anyone reads. */
const RECENT_MOVES = 3;

export function History({ entries }: { entries: HistoryEntry[] }) {
  const [all, setAll] = useState(false);
  if (entries.length === 0) {
    return <p className="fineprint">No history yet — this has not moved.</p>;
  }
  const hidden = all ? 0 : Math.max(0, entries.length - RECENT_MOVES);
  return (
    <section className="history">
      <h3 className="history__title">History</h3>
      {hidden > 0 && (
        <button className="linkish history__more" type="button" onClick={() => setAll(true)}>
          Show all {entries.length} moves
        </button>
      )}
      <ol className="history__list">
        {entries.slice(hidden).map((entry, index) => (
          <li key={`${entry.at}-${index}`} className="history__item">
            <span className="history__who">
              {entry.actor_label}
              {/* The staff member behind the handle, sent to reviewers only. */}
              {entry.actor && (
                <span className="history__person">
                  {entry.actor.name} · {entry.actor.designation}
                </span>
              )}
            </span>
            <span className="history__what">
              {entry.from_stage} → {entry.to_stage}
            </span>
            {entry.reason && <span className="history__why">{entry.reason}</span>}
            <time className="history__when" dateTime={entry.at}>
              {whenMoment(entry.at)}
            </time>
          </li>
        ))}
      </ol>
    </section>
  );
}

/* Who on the Standing Committee passed this nomination on.
 *
 * What the Category Incharge reads first. It is the same thing a signature on a
 * paper file tells them - a Head of Department's pass reads differently from a
 * faculty member's - and it grants nothing: the decision below is still theirs,
 * made and confirmed by them (design rules §2, rules 1 and 6). */
export function PassedBy({ pass }: { pass: CommitteePass }) {
  const person = pass.person;
  return (
    <section className="passed-by" aria-label="Passed by the Standing Committee">
      <span className="passed-by__label">Passed by the Standing Committee</span>
      {person ? (
        <span className="passed-by__who">
          <strong>{person.name}</strong>
          <span className="passed-by__role">
            {person.designation}
            {person.department && ` · ${person.department}`}
          </span>
          {person.is_demo && <span className="demo-badge">Demo account</span>}
        </span>
      ) : (
        <span className="passed-by__who">
          <span className="passed-by__role">No account on record for this reviewer.</span>
        </span>
      )}
      <time className="passed-by__when" dateTime={pass.at}>
        {whenMoment(pass.at)}
      </time>
      {pass.note && <q className="passed-by__note">{pass.note}</q>}
    </section>
  );
}
