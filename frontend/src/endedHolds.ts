/* Which ended holds this browser has already told its student about.
 *
 * Once a hold's deadline has passed there is nothing left for the student to do:
 * their Head of Department decides. So it is said once, on the first sign-in that
 * finds it, and not on every page after that. The nomination itself keeps saying
 * so under My nominations.
 *
 * Remembered in this browser, like the theme. A private window or blocked storage
 * only means it is said again at the next sign-in, never that the page breaks.
 * What is kept is the nomination's id and its deadline - no name, no title - so a
 * shared machine keeps nothing that tells one student from another, and a hold
 * given more time that then runs out again is said once more.
 */

import type { NominationSummary } from "./api/types";

const KEY = "edurev.endedHoldsShown";
/* Room for every student who signs in on one shared lab machine; the oldest go first. */
const KEEP = 200;

function keyOf(item: NominationSummary): string {
  return `${item.id}@${item.hold?.until ?? ""}`;
}

function shownBefore(): string[] {
  try {
    const kept: unknown = JSON.parse(window.localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(kept) ? kept.filter((entry): entry is string => typeof entry === "string") : [];
  } catch {
    return [];
  }
}

/** The student's nominations whose hold has ended and that this browser has not shown yet. */
export function endedHoldsNotShown(items: NominationSummary[]): NominationSummary[] {
  const shown = new Set(shownBefore());
  return items.filter((item) => item.stage === "on_hold" && item.hold?.ended && !shown.has(keyOf(item)));
}

/** Remember these ended holds as shown, so the next sign-in does not show them again. */
export function rememberShown(items: NominationSummary[]): void {
  const kept = Array.from(new Set([...shownBefore(), ...items.map(keyOf)]));
  try {
    window.localStorage.setItem(KEY, JSON.stringify(kept.slice(-KEEP)));
  } catch {
    /* Not remembered; shown once more at the next sign-in. */
  }
}
