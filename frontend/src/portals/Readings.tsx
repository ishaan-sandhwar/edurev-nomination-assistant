/* What was read out of each attached document, and the link that checks it.
 *
 * The reviewer's page has the certificate itself in the viewer above. This panel
 * is the other half: the values a machine pulled off it, and — where the issuing
 * authority publishes a lookup — an address with the identifier already in it, so
 * confirming a credential is one click rather than a search.
 *
 * The link is the whole point of the panel and it is worth being exact about what
 * it does. This system does not fetch it, and does not report a verdict from it.
 * It builds the issuer's own address from the identifier it read and hands it to
 * a person. A committee reading NPTEL's page is trusting NPTEL; a committee
 * reading our opinion would be trusting us (design rules §2, rule 2).
 *
 * Two links are shown where they differ. The one printed on the document is
 * displayed and never followed, and it is labelled when it is not on a domain
 * registered to the issuer — that is a comparison of two strings, not a claim
 * about anybody.
 */

import type { ExtractionResult } from "../api/types";
import { safeHref } from "../api/links";
import { OTHER_DOCUMENT, addedByStudent } from "../extraDocument";
import { ROUTE_LABELS, documentTypeLabel, fieldLabel, fieldValue } from "../plain";
import "./Readings.css";


export function Readings({ readings }: { readings: ExtractionResult[] }) {
  if (readings.length === 0) return null;

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">What the documents say</h2>
        <span className="chip chip--unknown">read, not verified</span>
      </header>

      {readings.map((reading, index) => {
        const check = reading.verification;
        return (
          <article className="reading" key={reading.document_id || reading.source_label}>
            <header className="reading__head">
              <span className="reading__name">
                Document {index + 1}: {documentTypeLabel(reading.document_type)}
                {reading.attached_for === OTHER_DOCUMENT && (
                  <span className="reading__added">{addedByStudent(reading.student_label)}</span>
                )}
              </span>
              <span className="reading__route">
                {ROUTE_LABELS[reading.route] ?? reading.route}
              </span>
            </header>

            {reading.fields.length > 0 ? (
              <dl className="reading__fields">
                {reading.fields.map((field) => (
                  <div
                    className="reading__row"
                    key={field.name}
                    data-check={field.needs_review}
                  >
                    <dt>{fieldLabel(field.name)}</dt>
                    <dd>
                      {fieldValue(field.name, field.value)}
                      {field.needs_review && (
                        <span className="reading__confirm">
                          unclear on the page - check it there
                        </span>
                      )}
                    </dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p className="readout__empty">
                Nothing could be read from this file automatically. It still counts as
                supplied — read the page above.
              </p>
            )}

            {check?.link?.url ? (
              <div className="reading__verify">
                <a
                  className="button button--primary"
                  href={safeHref(check.link.url)}
                  target="_blank"
                  rel="noreferrer noopener"
                >
                  Check at {check.issuer || "the issuer"}
                </a>
                {check.identifier && (
                  <span className="reading__id">{check.identifier}</span>
                )}
                <span className="reading__note">{check.link.instruction}</span>
              </div>
            ) : (
              <p className="reading__note">
                {check?.issuer
                  ? `${check.issuer} has no public page for checking this certificate. It rests on the document itself.`
                  : "There is no issuer website to check this document on. Read the page above."}
              </p>
            )}

            {check?.printed_link && check.printed_link !== check.link?.url && (
              <p className="reading__printed">
                Printed on the page: <code>{check.printed_link}</code> — displayed, not
                followed.
              </p>
            )}

            {reading.flags.map((flag) => (
              <p className="reading__flag" key={flag.code}>
                {flag.message}
              </p>
            ))}
          </article>
        );
      })}
    </section>
  );
}
