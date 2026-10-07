/* The one row a student may add beyond the checklist (asked for on 7 October 2026):
 * a document that supports the claim and is on no list, described in the
 * student's own words. It is read like every other file, it is never counted in
 * the checklist or its meter, and the Committee sees it marked as added by the
 * student. The server knows the same code (portal.OTHER_DOCUMENT).
 */

export const OTHER_DOCUMENT = "OTHER_DOCUMENT";
export const OTHER_DOCUMENT_LABEL = "Another document";
/* The server keeps 80 characters of the description (matrices.MAX_TYPED_CHARS). */
export const MAX_DESCRIPTION = 80;

/* How a reviewer is told where the file came from. */
export function addedByStudent(description: string | null | undefined): string {
  const words = (description ?? "").trim();
  return `Added by the student, not on the University's checklist${words ? `: ${words}` : ""}`;
}
