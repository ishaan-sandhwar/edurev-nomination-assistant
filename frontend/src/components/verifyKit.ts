/* Small rules shared by the Verify box, the card row and the box a send opens.
 * Kept out of the component files so fast refresh keeps working there. */

import type { ExtractionResult, NotCheckedEntry, NotCheckedReasons } from "../api/types";

/* A document the issuer's site could check and that has not been: the server's own
   call, made when the page was read (src/verification/not_checked.py). */
export function waitsForCheck(reading: ExtractionResult): boolean {
  return reading.verification?.accepts_link === true;
}

/* Whether a picked reason can be kept as it is: "Something else" needs words. */
export function reasonIsComplete(offered: NotCheckedReasons, value: NotCheckedEntry): boolean {
  if (!value.reason) return false;
  if (value.reason !== offered.other) return true;
  return value.detail.trim().length >= offered.min_other_chars;
}
