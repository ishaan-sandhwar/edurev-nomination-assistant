/* The words for a reviewer's moves, shared by the bar over an open nomination and
 * the box the decision is confirmed in.
 *
 * The Standing Committee's own screen in UMS says "Recommend" and "Not recommend",
 * and those are the Committee's words here too (10 November 2026): its pass is a
 * recommendation to the Category Incharge, and the box that confirms it says where
 * the nomination goes. The server's moves are unchanged - "approve" and "reject"
 * - and so is what each of them does.
 */

import type { Role, WorkflowAction } from "../api/types";
import { SIGN } from "../components/chartKit";

export type ReviewRole = Exclude<Role, "admin" | "hos" | "cos">;

/* A move as a button names it. Empty where a desk does not have the move. */
export const MOVE_LABEL: Record<string, Record<ReviewRole, string>> = {
  approve: { student: "Submit", committee: "Recommend", incharge: "Accept" },
  hold: { student: "", committee: "Hold", incharge: "" },
  extend: { student: "", committee: "Give more time", incharge: "" },
  return: { student: "", committee: "Return", incharge: "Return" },
  reject: { student: "", committee: "Not recommend", incharge: "Reject" },
};

/* What the move does, in one line under the choice: where the nomination goes
   and what the student is told. */
export const MOVE_EFFECT: Record<string, Record<ReviewRole, string>> = {
  approve: {
    student: "",
    committee: "Goes to the Category Incharge, with what you grant.",
    incharge: "Accepted. It is added to the decision sheet.",
  },
  hold: {
    student: "",
    committee:
      "Stays with you. The student is asked to add what you list by the date; after it, you decide.",
    incharge: "",
  },
  extend: { student: "", committee: "The student gets until the new date.", incharge: "" },
  return: {
    student: "",
    committee: "Goes back to the student to change and send again.",
    incharge: "Goes back to the student to change and send again.",
  },
  reject: {
    student: "",
    committee:
      "Ends here, and the student is shown your reason. It does not reach the Category Incharge.",
    incharge: "Ends here, and the student is shown your reason.",
  },
};

/* The sign each move leaves the nomination with - the one its badge then wears. */
export const MOVE_SIGN: Record<string, string> = {
  approve: SIGN.accepted,
  hold: SIGN.hold,
  extend: SIGN.hold,
  return: SIGN.returned,
  reject: SIGN.rejected,
};

/* The order the bar lists a desk's moves in: the one that ends it first, the one
   that moves it on last, where the eye and the hand finish. */
const BAR_ORDER: WorkflowAction[] = ["reject", "return", "extend", "hold", "approve"];

/* The moves this desk may make on this nomination now, as the bar draws them. */
export function movesFor(available: WorkflowAction[], role: ReviewRole): WorkflowAction[] {
  return BAR_ORDER.filter((action) => available.includes(action) && MOVE_LABEL[action]?.[role]);
}
