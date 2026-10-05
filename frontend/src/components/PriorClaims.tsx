/* What the documents in this packet have already been claimed for.
 *
 * The account this exists for is first-hand: the same certificate went into two
 * nominations and both were approved, because nothing on either screen said there
 * had been a first. Two questions were tangled together there, and only one of
 * them belongs to software.
 *
 *   May one achievement support two benefits?  Policy. Unanswered. Not ours.
 *   Was the committee told there was a first?  Record. Ours, and now answered.
 *
 * So this panel reports and stops (docs/data_gaps.md §7). It carries no alarm
 * colour, no count badge competing for attention, and no word that decides the
 * question the published criteria left open — the wording is generated on the
 * server, where a test sweeps it for verdict language, and the browser lays it
 * out rather than phrasing it (design rules §2, rules 2 and 7).
 *
 * Documents with nothing against them collapse to a single line. A reviewer needs
 * to know the check ran; they do not need four rows saying nothing happened.
 */

import type { ExtractionResult, PriorClaimReport } from "../api/types";
import { whenDay } from "../portals/Shared";
import { fileName, spokenCategory } from "../plain";
import { InfoButton } from "./InfoButton";
import "./PriorClaims.css";

interface PriorClaimsProps {
  claims: PriorClaimReport | undefined;
  /* The packet's readings, so each file is named by what it is. */
  readings?: ExtractionResult[];
}

export function PriorClaims({ claims, readings }: PriorClaimsProps) {
  const documents = claims?.documents ?? [];
  if (documents.length === 0) return null;

  const found = documents.filter((item) => item.has_prior_use);
  const clear = documents.length - found.length;

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Earlier use</h2>
        {found.length > 0 && <span className="chip chip--pending">Look at this</span>}
        {/* The limit of the finding, one click from the finding rather than kept in
            a policy document somewhere else. */}
        <InfoButton title="Earlier use" text={claims?.note} />
      </header>

      {found.length === 0 ? (
        <p className="claims__clear">
          No earlier nomination holds any of these {documents.length === 1 ? "pages" : "documents"}.
        </p>
      ) : (
        <>
          {found.map((document) => (
            <article key={document.document_id} className="claims__doc">
              <header className="claims__head">
                <span className="claims__name">{fileName(document.label, readings)}</span>
              </header>
              <p className="claims__headline">{document.headline}</p>

              <ul className="claims__uses">
                {document.uses.map((use) => (
                  <li key={`${use.nomination_id}-${use.matched_on}`} className="claims__use">
                    <span className="claims__where">
                      Earlier nomination · {spokenCategory(use.category)}
                    </span>
                    <span className="claims__detail">{use.detail}</span>
                    <span className="claims__when">
                      Submitted {whenDay(use.recorded_at)}
                      {use.settled_at && ` · decided ${whenDay(use.settled_at)}`}
                    </span>
                  </li>
                ))}
              </ul>
            </article>
          ))}

          {clear > 0 && (
            <p className="claims__clear">
              {clear} other {clear === 1 ? "document" : "documents"}: no earlier
              nomination holds {clear === 1 ? "it" : "them"}.
            </p>
          )}
        </>
      )}

    </section>
  );
}
