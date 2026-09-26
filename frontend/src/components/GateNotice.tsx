/* Whether the student can apply under the category they opened, said at the top of
 * the claim form.
 *
 * Read from the student's standing alone (src/eligibility/gate.py via
 * /api/categories/open), so it is known before the form paints and changes only
 * when the profile does - never while they type a figure into the claim. What the
 * claim itself adds (a revenue amount under the lowest slab, say) is said beside
 * the Save button, which is where it stops them.
 *
 * Asked for on 26 September 2026: a student whose CGPA misses a category's bar
 * is told so, with their figure and the bar, instead of being let through to a
 * reviewer who can only turn it down.
 */

import type { SubmissionGate } from "../api/types";
import "./GateNotice.css";

export function GateNotice({
  gate,
  onProfile,
  onChooseCategory,
}: {
  gate: SubmissionGate | undefined;
  onProfile: () => void;
  onChooseCategory: () => void;
}) {
  if (!gate) return null;

  if (gate.can_apply) {
    if (gate.cautions.length === 0) return null;
    return (
      <div className="gate gate--caution" role="note">
        <ul className="gate__list">
          {gate.cautions.map((caution) => (
            <li key={caution.code}>{caution.text}</li>
          ))}
        </ul>
      </div>
    );
  }

  const closed = gate.is_closed;
  const fromProfile = gate.reasons.some((reason) => reason.where === "profile");
  return (
    <div className={`gate ${closed ? "gate--closed" : "gate--needs"}`} role="status">
      <p className="gate__title">
        {closed ? "You can’t apply for this category." : "Fill in your profile to apply."}
      </p>
      <ul className="gate__list">
        {gate.reasons.map((reason) => (
          <li key={reason.code}>{reason.text}</li>
        ))}
      </ul>
      <div className="gate__actions">
        {fromProfile && (
          <button className="linkish" type="button" onClick={onProfile}>
            {closed ? "Check your profile" : "Open your profile"}
          </button>
        )}
        {closed && (
          <button className="linkish" type="button" onClick={onChooseCategory}>
            Choose another category
          </button>
        )}
      </div>
    </div>
  );
}
