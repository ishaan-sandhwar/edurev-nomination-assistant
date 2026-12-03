/* The reviewer's worklist: what to confirm, and what has been confirmed already.
 *
 * This is the screen the Standing Committee spends its time on, so the shape is
 * driven by that rather than by completeness. Short labels, the stated figure
 * beside each one, and the source to check it against — a reviewer with sixty
 * nominations behind them should be able to work down a column without reading a
 * paragraph per row.
 *
 * Three things it is careful about:
 *
 * **A tick is not a decision.** It records that a person looked. The nomination
 * still moves only through the buttons below, with an explicit confirmation
 * (design rules §2, rules 1 and 6), and a fully ticked list approves nothing.
 *
 * **A tick is not an accusation either.** Every point names a value and the
 * source it is compared against. None of them says a document is false, and the
 * absence of a tick means nobody has looked yet — never that something is wrong.
 *
 * **The Category Incharge reads the Committee's ticks rather than repeating them.**
 * That is the whole reason these are stored on the server instead of in the
 * browser: the process is sequential, and asking the second reviewer to verify
 * the same certificate again is the duplicated effort this project exists to
 * remove (design rules §1).
 */

import { useState } from "react";
import { ApiError, setCheck } from "../api/client";
import type { CheckPoint, CheckRecord, Role } from "../api/types";
import { InfoButton } from "../components/InfoButton";
import { doneCount } from "./deskKit";
import { whenMoment } from "./Shared";

/* Where a reviewer looks to confirm a point, said as an instruction. */
function whereToCheck(against: string): string {
  return against === "UMS" ? "check in UMS" : `check against ${against}`;
}

interface ChecksProps {
  nominationId: string;
  points: CheckPoint[];
  checks: Record<string, CheckRecord>;
  /* False once the nomination is settled, so a decided record reads as a record
     rather than as something still being worked on. */
  editable: boolean;
  role: Role;
  onChanged: (checks: Record<string, CheckRecord>) => void;
  /* Inside a card or a popup, which already carries the title. */
  inDialog?: boolean;
}

/* The list of points. On the reviewer's desk the column shows how far the
   checking has got, and this opens in the card beside it when the reviewer works
   through them (the ask of 5 October 2026, kept by the column of 3 December
   2026). */
export function Checks({
  nominationId,
  points,
  checks,
  editable,
  role,
  onChanged,
  inDialog = false,
}: ChecksProps) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  /* Which points the system settled for itself. The server decides this and says
     so on the point, rather than the browser re-deriving it from the record
     comparison - it was doing that for identity points only, and every other kind
     the system had already compared still carried a checkbox: the CGPA it had
     matched against the record, the packet names it had read off every page, the
     credential the issuer itself confirmed. One rule, one place. */
  const settledFor = (point: CheckPoint) => point.settled_by;

  const automatic = points.filter((point) => settledFor(point)).length;
  const done = doneCount(points, checks);

  async function toggle(code: string, next: boolean): Promise<void> {
    setBusy(code);
    setError(null);
    try {
      onChanged((await setCheck(nominationId, code, next)).checks);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That could not be recorded.");
    } finally {
      setBusy(null);
    }
  }

  if (points.length === 0) {
    return (
      <section className="panel">
        {!inDialog && (
          <header className="panel__head">
            <h2 className="panel__title">To verify</h2>
          </header>
        )}
        <p className="readout__empty">
          Nothing on this nomination turns on a figure or a credential. Read the
          evidence beside this and decide.
        </p>
      </section>
    );
  }

  return (
    <section className={inDialog ? "checks-dialog" : "panel"}>
      <header className="panel__head">
        {/* In a card or a popup, its title line already says how many are done. */}
        {!inDialog && <h2 className="panel__title">To verify</h2>}
        {!inDialog && (
          <span className={`chip ${done === points.length ? "chip--met" : "chip--unknown"}`}>
            {done} of {points.length}
          </span>
        )}
        <InfoButton
          title="About these ticks"
          text={[
            "A tick records that you looked, with your name and the time. It decides nothing and grants nothing - only a decision you confirm moves this nomination.",
            automatic > 0
              ? `${automatic === 1 ? "One line" : `${automatic} lines`} have no box: they were checked against the record for you.`
              : "",
          ]
            .filter(Boolean)
            .join("\n")}
        />
      </header>

      <ul className="checks">
        {points.map((point) => {
          const record = checks[point.code];
          /* A point the Committee ticked is shown to the Incharge as
             already confirmed, with who confirmed it. They can still tick it
             themselves; the label just stops them starting from nothing. */
          const byOther = record && record.role !== role;
          const auto = settledFor(point);

          /* Settled by the comparison: rendered as a statement rather than as a
             box. There is nothing for a reviewer to do with it, and a ticked box
             they did not tick would misreport who checked what. */
          if (auto) {
            return (
              <li className="checks__item" key={point.code} data-done data-auto>
                <div className="checks__row checks__row--auto">
                  <span className="checks__mark" aria-hidden="true">
                    &#10003;
                  </span>
                  <span className="checks__body">
                    <span className="checks__label">{point.label}</span>
                    <span className="checks__meta">
                      {point.settled_value && (
                        <b className="checks__value">{point.settled_value}</b>
                      )}
                      <span className="checks__against">checked against {auto}</span>
                    </span>
                  </span>
                </div>
              </li>
            );
          }

          return (
            <li className="checks__item" key={point.code} data-done={Boolean(record)}>
              <label className="checks__row">
                <input
                  type="checkbox"
                  checked={Boolean(record)}
                  disabled={!editable || busy === point.code}
                  onChange={(event) => toggle(point.code, event.target.checked)}
                />
                <span className="checks__body">
                  <span className="checks__label">{point.label}</span>
                  <span className="checks__meta">
                    {point.value && <b className="checks__value">{point.value}</b>}
                    <span className="checks__against">{whereToCheck(point.against)}</span>
                  </span>
                  {byOther && (
                    <span className="checks__who">
                      Confirmed by{" "}
                      {record.person
                        ? `${record.person.name} (${record.person.designation})`
                        : `the ${record.role_label}`}{" "}
                      · {whenMoment(record.at)}
                    </span>
                  )}
                </span>
              </label>
            </li>
          );
        })}
      </ul>

      {error && <p className="notice notice--gap">{error}</p>}
    </section>
  );
}
