/* Which ended holds the student has already been told about.
 *
 * Once a hold's deadline has passed there is nothing left for the student to do:
 * their Head of Department decides. So it is said once, on the first sign-in that
 * finds it, and not on every page after that. The nomination itself keeps saying
 * so under My nominations.
 *
 * The server remembers that it was said (`hold.told`), not the browser. Until
 * 23 November 2026 the browser did, and a browser keeps such things per web
 * address: on the college server every new link to the portal showed the box
 * again, and so did a second browser, a private window or a phone. What the
 * server keeps is the deadline that was told, so a hold given more time that then
 * runs out again is said once more.
 */

import { tellHoldEnded } from "./api/client";
import type { NominationSummary } from "./api/types";

/* Where the browser used to keep the nominations it had told about. Emptied, so
   a shared lab machine keeps nothing of whose holds have ended. */
const OLD_KEY = "edurev.endedHoldsShown";
try {
  window.localStorage.removeItem(OLD_KEY);
} catch {
  /* Storage refused: then nothing was kept there either. */
}

/* Told on this page already. The list is asked for again every few seconds, and
   the server's answer can come back before the note below has landed - or not
   change at all, if the note was lost - so one page never opens the box twice. */
const toldHere = new Set<string>();

function keyOf(item: NominationSummary): string {
  return `${item.id}@${item.hold?.until ?? ""}`;
}

/** The student's nominations whose hold has ended and that they have not been told about. */
export function endedHoldsNotShown(items: NominationSummary[]): NominationSummary[] {
  return items.filter(
    (item) =>
      item.stage === "on_hold" &&
      item.hold?.ended &&
      !item.hold.told &&
      !toldHere.has(keyOf(item)),
  );
}

/** Note these ended holds as told, on this page and on the server, so no later sign-in shows them. */
export function rememberShown(items: NominationSummary[]): void {
  for (const item of items) {
    toldHere.add(keyOf(item));
    /* A note that does not land costs one more showing at the next sign-in, no more. */
    tellHoldEnded(item.id).catch(() => undefined);
  }
}
