/* The holder name printed on each document in a packet, side by side.
 *
 * The Standing Committee already does this by hand — the transcript goes on the
 * table and the name on it is matched against every certificate. This panel is
 * that comparison, laid out so it takes seconds instead of minutes.
 *
 * Nothing here is a verdict, and the wording is the server's own rather than a
 * second copy written in the browser: the sentence explaining a difference is
 * checked by a hard-rule test in `tests/test_names.py`, and a paraphrase here
 * would be a second sentence no test guards (design rules §2, rule 2).
 *
 * A difference is not a disagreement. Surname first, an initial, a middle name
 * one issuer omits — each is rendered as consistent, in the ordinary ink, with
 * the reason beside it. Only an outright difference is marked, because a panel
 * that raises its voice at every spelling variation is one a reviewer stops
 * reading by the second nomination.
 */

import type { NameCheck as NameCheckReport, NamePair } from "../api/types";
import "./NameCheck.css";

const AGREEMENT_LABELS: Record<NamePair["agreement"], string> = {
  same: "same",
  order_differs: "surname first",
  initials_match: "abbreviated",
  partial: "shorter",
  different: "not the same",
};

export function NameCheck({ check }: { check?: NameCheckReport }) {
  /* Absent on a nomination served by an older build, and empty whenever no
     document printed a name — most pages do not. Neither is a gap to report:
     demanding a name would invent a requirement the University never published. */
  if (!check?.has_anything_to_show) return null;

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Whose documents these are</h2>
        <span className={`chip ${check.is_consistent ? "chip--met" : "chip--unknown"}`}>
          {check.is_consistent ? "one name" : "check this"}
        </span>
      </header>

      <p className="fineprint">{check.note}</p>

      <div className="card">
        <ul className="names">
          {check.readings.map((item) => (
            <li key={`${item.source_label}:${item.printed}`} className="names__row">
              <span className="names__printed">{item.printed}</span>
              <span className="names__source">{item.source_label}</span>
              {/* A read the extractor was unsure of is shown and kept out of the
                  comparison: a difference produced by a bad scan says something
                  about the scan, not about the packet. */}
              {!item.is_comparable && (
                <span className="names__aside">read too faintly to compare</span>
              )}
            </li>
          ))}
        </ul>

        {check.pairs.length > 0 && (
          <ul className="pairs">
            {check.pairs.map((pair) => (
              <li
                key={`${pair.left}:${pair.right}`}
                className="pair"
                data-consistent={pair.is_consistent}
              >
                <span className="pair__mark">{AGREEMENT_LABELS[pair.agreement]}</span>
                <span className="pair__body">
                  <span className="pair__names">
                    {pair.left_printed} <span className="pair__vs">against</span>{" "}
                    {pair.right_printed}
                  </span>
                  <span className="pair__where">
                    {pair.left} · {pair.right}
                  </span>
                  {pair.note && <span className="pair__note">{pair.note}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
