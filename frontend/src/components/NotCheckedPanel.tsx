/* What the student said about documents the issuer's site could check and nobody did.
 *
 * Beside the pages, so a reviewer weighs it while looking at them. It is the
 * student's statement, shown as they gave it - never a finding about the document
 * (design rules §2, rule 2) - and each line is attached to its document (rule 8).
 * Where the issuer has a page, the link is here too: checking it is one click.
 */

import { useEffect, useState } from "react";
import { notCheckedReasons } from "../api/client";
import { safeHref } from "../api/links";
import type { ExtractionResult, NotCheckedEntry, NotCheckedReasons } from "../api/types";
import { documentTypeLabel } from "../plain";
import { InfoButton } from "./InfoButton";
import "./VerifyDocument.css";

export function NotCheckedPanel({
  readings,
  given,
}: {
  readings: ExtractionResult[];
  given?: Record<string, NotCheckedEntry>;
}) {
  const [offered, setOffered] = useState<NotCheckedReasons | null>(null);
  const rows = readings.filter((reading) => reading.verification?.accepts_link === true);
  const wanted = rows.length > 0;

  useEffect(() => {
    if (!wanted) return;
    let live = true;
    notCheckedReasons()
      .then((list) => {
        if (live) setOffered(list);
      })
      .catch(() => {
        /* The reason's code still shows below; only its wording waits. */
      });
    return () => {
      live = false;
    };
  }, [wanted]);

  if (!wanted) return null;

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Not checked on the issuer&rsquo;s site</h2>
        <InfoButton
          title="Not checked on the issuer's site"
          text="The issuer's own site could check these documents, and no page was opened for them. The student was asked why; their answer is shown as they gave it. Where the issuer has a page, the link opens it."
        />
      </header>
      <ul className="notchecked">
        {rows.map((reading) => {
          const entry = given?.[reading.document_id];
          const wording = entry
            ? (offered?.reasons.find((item) => item.code === entry.reason)?.text ?? entry.reason)
            : null;
          const page = reading.verification?.link;
          return (
            <li key={reading.document_id} className="notchecked__row">
              <span className="notchecked__name">
                {documentTypeLabel(reading.document_type)}
                {reading.verification?.issuer ? ` from ${reading.verification.issuer}` : ""}
              </span>
              <span className="notchecked__said">
                {wording ? (
                  <>
                    Student&rsquo;s reason: {wording}
                    {entry?.detail ? ` - "${entry.detail}"` : ""}
                  </>
                ) : (
                  "No reason given - sent before this was asked."
                )}
              </span>
              {page && (
                <a href={safeHref(page.url)} target="_blank" rel="noopener noreferrer">
                  Open the issuer&rsquo;s page
                </a>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
