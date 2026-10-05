/* The few things about an uploaded page that must not wait to be found.
 *
 * Most of what is read from a page is shown where it belongs, in the readings.
 * These are different: a label in the file saying an AI tool made it, a picture
 * with nothing on it, a page that talks to whoever reads it. A reviewer who opens
 * a nomination sees them first, at the top, and so does the student before they
 * send it. One line each; the full wording - what was found, the ordinary reason
 * it can happen, what settles it - is one click away.
 *
 * Each line is about a page, never about the student (design rules §2, rule 8),
 * and none of them says the page is false (rule 2): the wording is the server's.
 */

import { useState } from "react";
import type { ExtractionResult } from "../api/types";
import { type Alert, alertsIn } from "./alertKit";
import { Overlay } from "./Overlay";
import "./DocumentAlerts.css";

export function DocumentAlerts({
  readings,
  showPage = true,
}: {
  readings: ExtractionResult[];
  /* False inside one file's own card, where naming the page again is noise. */
  showPage?: boolean;
}) {
  const [shown, setShown] = useState<Alert | null>(null);
  const alerts = alertsIn(readings);
  if (alerts.length === 0) return null;

  return (
    <>
      <ul className="doc-alerts" aria-label="Look at these pages first">
        {alerts.map((alert) => (
          <li key={alert.key} className={`doc-alert doc-alert--${alert.tone}`}>
            <span className="doc-alert__icon" aria-hidden="true">
              {alert.tone === "gap" ? "!" : "i"}
            </span>
            <span className="doc-alert__text">
              <strong>{alert.headline}</strong>
              {showPage && <span className="doc-alert__page">{alert.page}</span>}
            </span>
            <button className="doc-alert__more" type="button" onClick={() => setShown(alert)}>
              Why
            </button>
          </li>
        ))}
      </ul>
      <Overlay
        open={shown !== null}
        onClose={() => setShown(null)}
        title={shown?.headline ?? ""}
        subtitle={showPage ? shown?.page : undefined}
        size="sm"
      >
        {shown && <p className="doc-alert__full">{shown.message}</p>}
      </Overlay>
    </>
  );
}
