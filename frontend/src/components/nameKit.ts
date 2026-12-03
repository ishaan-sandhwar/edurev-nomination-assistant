/* Whose name a page carries, and whether it is the name on the nomination.
 *
 * Shared by the page card (EvidenceViewer) and the column on the reviewer's
 * desk, so the two never disagree about the same page. A comparison of two strings, never
 * a finding about the page or the person (design rules §2, rules 2 and 8).
 */

import type { CandidateDossier, ExtractedField } from "../api/types";

/* Words of a name, lower-cased, without punctuation or honorifics. */
function nameWords(name: string): string[] {
  const honorifics = new Set(["mr", "mrs", "ms", "miss", "dr", "prof", "shri", "smt", "kumari"]);
  return name
    .toLowerCase()
    .replace(/[^\p{L}\s]/gu, " ")
    .split(/\s+/)
    .filter((word) => word && !honorifics.has(word));
}

/* The same person's name, written the same way or in another order or case.
   The shorter name must carry at least two words, all of them in the longer one:
   a first name alone ("Ishaan") is not enough to say two names are the same. */
export function sameName(stated: string, printed: string): boolean {
  const left = nameWords(stated);
  const right = nameWords(printed);
  if (left.length === 0 || right.length === 0) return false;
  const [shorter, longer] = left.length <= right.length ? [left, right] : [right, left];
  if (shorter.length < 2) return false;
  const pool = new Set(longer);
  return shorter.every((word) => pool.has(word));
}

/* The holder's name as the page prints it: the reading of the whole page first,
   then the holder field. Empty when neither was read. */
export function printedNameOf(fields: ExtractedField[], dossier: CandidateDossier | undefined): string {
  return (
    dossier?.identity?.full_name ||
    fields.find((field) => field.name === "holder_name")?.value ||
    ""
  );
}
