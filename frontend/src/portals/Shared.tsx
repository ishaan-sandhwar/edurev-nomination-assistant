/* Pieces both portals draw.
 *
 * The stage badge is shape-and-word first, colour second, for the same reason the
 * eligibility glyphs are: a stage has to be readable in a screenshot pasted into
 * an email, on a projector, and by someone who does not distinguish red from
 * green. The word is always present; the colour only reinforces it.
 */

import type { HistoryEntry, Stage } from "../api/types";

const STAGE_TONE: Record<Stage, string> = {
  draft: "pending",
  committee_review: "unknown",
  hod_review: "unknown",
  accepted: "met",
  returned: "gap",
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
            <time className="history__when">{entry.at.replace("T", " ")}</time>
          </li>
        ))}
      </ol>
    </section>
  );
}
