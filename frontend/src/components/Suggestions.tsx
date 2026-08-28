/* Which categories this document could support.
 *
 * The first question a student has after uploading anything, answered before they
 * ask it. Three things this panel is careful about.
 *
 * **It offers, it does not filter.** A category missing from this list is one
 * nothing in the document pointed at. It is not one the student may not choose,
 * and there is deliberately no "unavailable" state to render: the select above
 * still holds every category on the portal (design rules §2, rule 7).
 *
 * **It shows how it knows.** A suggestion read off the document's type is a
 * different kind of claim from one read off its wording, and the two are labelled
 * differently. A student deciding between Internship Beyond Curriculum and Grade
 * Upgradation for the same letter is making a real choice about which benefit to
 * pursue; the reason is what they have to decide on.
 *
 * **Choosing is one click and reversible.** Picking a suggestion sets the category
 * above. Nothing is submitted, and the student can change it back.
 */

import type { SuggestionSet } from "../api/types";
import "./Suggestions.css";

/* How the route that produced the ranking is described to a student. Kept short:
   the detail belongs in each suggestion's reason, not in a banner. */
const METHOD_LABELS: Record<string, string> = {
  rules: "from what kind of document this is",
  tfidf: "from the wording on the page",
};

interface SuggestionsProps {
  suggested: SuggestionSet;
  /* The category currently selected on the form, so the chosen one reads as chosen. */
  current: string;
  onChoose: (category: string) => void;
}

export function Suggestions({ suggested, current, onChoose }: SuggestionsProps) {
  const { suggestions, notes, method, is_confident } = suggested;

  if (suggestions.length === 0) {
    return (
      <div className="sugg sugg--empty">
        {notes.map((note) => (
          <p key={note} className="sugg__note">
            {note}
          </p>
        ))}
      </div>
    );
  }

  return (
    <div className="sugg">
      <p className="sugg__head">
        <span className="sugg__title">Could support</span>
        <span className="sugg__method">{METHOD_LABELS[method] ?? method}</span>
      </p>

      <ul className="sugg__list">
        {suggestions.slice(0, 3).map((item, index) => {
          const chosen = item.category === current;
          return (
            <li
              key={item.category}
              className={`sugg__item ${index === 0 && is_confident ? "sugg__item--lead" : ""}`}
            >
              <div className="sugg__row">
                <span className="sugg__label">{item.label}</span>
                <button
                  type="button"
                  className={`sugg__pick ${chosen ? "sugg__pick--on" : ""}`}
                  onClick={() => onChoose(item.category)}
                  disabled={chosen}
                >
                  {chosen ? "Selected" : "Use this"}
                </button>
              </div>
              <p className="sugg__why">{item.why}</p>
            </li>
          );
        })}
      </ul>

      <p className="sugg__note">
        Suggestions only. Every category stays open in the selector above — this
        ranking is what the document pointed at, not what you may apply for.
      </p>
    </div>
  );
}
