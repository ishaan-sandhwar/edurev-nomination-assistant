/* Pieces both portals draw.
 *
 * The stage badge is shape-and-word first, colour second, for the same reason the
 * eligibility glyphs are: a stage has to be readable in a screenshot pasted into
 * an email, on a projector, and by someone who does not distinguish red from
 * green. The word is always present; the colour only reinforces it.
 */

import type { HistoryEntry, Stage } from "../api/types";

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
};

export function StageBadge({ stage, label }: { stage: Stage; label: string }) {
  return <span className={`chip chip--${STAGE_TONE[stage]}`}>{label}</span>;
}

/* Append-only, and shown that way: oldest first, nothing collapsible, no edit.
   A decision that could be quietly rewritten afterwards would not be a record. */
export function History({ entries }: { entries: HistoryEntry[] }) {
  if (entries.length === 0) {
    return <p className="fineprint">No history yet — this has not moved.</p>;
  }
  return (
    <section className="history">
      <h3 className="history__title">History</h3>
      <ol className="history__list">
        {entries.map((entry, index) => (
          <li key={`${entry.at}-${index}`} className="history__item">
            <span className="history__who">{entry.actor_label}</span>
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
