/* Where a document can be checked, and by whom.
 *
 * This is the panel a committee member looks at first, so it is built around one
 * question: is there somewhere outside this packet I can check this, and where.
 * The answer is a badge and a link, in that order, and nothing else competes with
 * them for attention.
 *
 * What it never does is say whether a document is real. Every sentence rendered
 * here is generated on the server, where a test reads all of them and fails the
 * build if verdict language appears (design rules §2, rule 2). The browser sorts
 * and styles; it does not phrase.
 *
 * The colour carries the tier, not the outcome. A community service certificate
 * shows as attested-only however impeccable it is, because no register covers it —
 * that is a fact about the category, not a mark against the student.
 */

import type { DocumentVerification } from "../api/types";
import { IssuerPage } from "./IssuerPage";
import { safeHref } from "../api/links";
import "./Provenance.css";

/* Which token family each tier borrows. Checkable and confirmed both read as
   settled because both mean an authority outside this packet can answer; the
   badge text is what separates "you can check" from "it was checked". */
const TIER_TONE: Record<DocumentVerification["tier"], string> = {
  issuer_confirmed: "met",
  issuer_checkable: "met",
  cross_document: "pending",
  attested_only: "pending",
};

interface ProvenanceProps {
  verification: DocumentVerification;
}

/* A badge or share link is given with the Verify button on the document's own card
   (src/components/VerifyDocument.tsx), not here: the box that used to sit in this
   panel was one students never opened (6 October 2026). */
export function Provenance({ verification }: ProvenanceProps) {
  const { badge, link, lines, needs_attention, printed_link, printed_link_origin } = verification;
  const tone = TIER_TONE[verification.tier] ?? "pending";
  const printedIsElsewhere =
    printed_link_origin === "unrecognised_domain" || printed_link_origin === "malformed";

  return (
    <div className="prov">
      <div className="prov__head">
        <span className={`chip chip--${tone}`}>{badge}</span>
        {needs_attention && <span className="chip chip--unknown">Look at this one</span>}
      </div>

      {link && (
        <p className="prov__link">
          <a href={safeHref(link.url)} target="_blank" rel="noopener noreferrer">
            {link.is_search_form ? "Open the issuer's verification page" : "Open the issuer's record"}
          </a>
          <span className="prov__instruction">{link.instruction}</span>
        </p>
      )}

      {/* What the reviewer will see for this file: the issuer's page as this system
          opened it. Shown to the student first because it is their record, and
          because a name the issuer's page does not carry is worth learning now
          rather than from a returned nomination (design rules §2, rule 7). */}
      {verification.capture && <IssuerPage capture={verification.capture} />}

      {printedIsElsewhere && printed_link && (
        <p className="prov__printed">
          <span className="prov__printed-label">Printed on the document</span>
          <code>{printed_link}</code>
        </p>
      )}

      <ul className="prov__lines">
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}
