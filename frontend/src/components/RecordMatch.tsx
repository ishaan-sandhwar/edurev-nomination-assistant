/* What the system already checked against the record, so a reviewer does not.
 *
 * The five UMS items used to be five prompts: open UMS, read a value, come back,
 * tick. Each one is a comparison of two values, and once both values are in front
 * of the system the comparison is not work for a person. This panel is the result
 * of doing it, and the tick column beside it only still carries what this could
 * not settle.
 *
 * Three things the panel is careful about.
 *
 * **A match is a comparison, not an approval.** The chip counts fields. It never
 * says "verified" about a student and there is no state in which this panel
 * advances a nomination (design rules §2, rule 1).
 *
 * **A difference shows both values.** A reviewer who is told "CGPA does not
 * match" has to go and look anyway; one who is shown 7.2 against 7.6 has already
 * done most of the looking. The ordinary reason travels with it, because most
 * differences are a stale figure or a name written another way.
 *
 * **No record means the prompts stay.** Where nothing could be compared this
 * panel says so plainly rather than rendering an empty success, and the manual
 * column is unchanged.
 */

import type { FieldMatch, MatchOutcome, RecordMatch } from "../api/types";
import { InfoButton } from "./InfoButton";
import "./RecordMatch.css";

const CHIP: Record<MatchOutcome, string> = {
  matched: "chip--met",
  differs: "chip--unknown",
  not_stated: "chip--unknown",
  no_record: "chip--unknown",
};

const BADGE: Record<MatchOutcome, string> = {
  matched: "Matches record",
  differs: "Differs",
  not_stated: "Not stated",
  no_record: "No record",
};

function Row({ item, onUms }: { item: FieldMatch; onUms: boolean }) {
  const both = item.outcome === "differs";
  /* A match against the sample record says so, like every other badge built on it. */
  const badge =
    item.outcome === "matched" && !onUms ? "Matches the sample record" : BADGE[item.outcome];
  return (
    <li className="match__row" data-outcome={item.outcome}>
      <div className="match__head">
        <span className="match__field">{item.label}</span>
        <span className={`chip ${CHIP[item.outcome]}`}>{badge}</span>
      </div>

      {both ? (
        <div className="match__pair">
          <div>
            <span className="match__caption">Student stated</span>
            <b>{item.stated || "—"}</b>
          </div>
          <div>
            <span className="match__caption">On record</span>
            <b>{item.on_record || "—"}</b>
          </div>
        </div>
      ) : (
        <p className="match__value">{item.on_record || item.stated || "—"}</p>
      )}

      {item.note && <p className="match__note">{item.note}</p>}
    </li>
  );
}

export function RecordMatchPanel({ match }: { match?: RecordMatch }) {
  if (!match || match.fields.length === 0) return null;

  const { matched, total, no_record_available: noRecord } = match.summary;
  const onUms = match.record_source === "ums";

  // When all fields match and a record was available, the Candidate Profile card already displays
  // the consolidated match badge, named by the record it compared against. Showing another
  // duplicate 5 rows in a separate card is redundant and clutters the reviewer's viewport.
  if (matched === total && !noRecord) {
    return null;
  }

  /* No record: one line, not a card of explanation - the ticks beside it are
     what the reviewer uses instead. */
  if (noRecord) {
    return (
      <section className="panel match--none">
        <p>
          <strong>{onUms ? "No UMS record found." : "No record to compare yet."}</strong>{" "}
          Check the student&rsquo;s details yourself and tick them.
        </p>
        <InfoButton title="About the record" text={match.source_note} />
      </section>
    );
  }

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">
          {onUms ? "Compared with UMS" : "Compared with a sample record"}
        </h2>
        <span className={`chip ${matched === total ? "chip--met" : "chip--unknown"}`}>
          {`${matched} of ${total} match`}
        </span>
        <InfoButton title="About the record" text={match.source_note} />
      </header>

      <ul className="match">
        {match.fields.map((item) => (
          <Row item={item} onUms={onUms} key={item.field} />
        ))}
      </ul>
    </section>
  );
}
