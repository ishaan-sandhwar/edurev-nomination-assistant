/* The claim's own figures, filled in from what the uploaded files say.
 *
 * A student uploads each document on its checklist row. The values the rules
 * need - a stipend, a duration, an amount, a count of hours - are then taken off
 * those files and shown here as a form, each beside the document it came from. The
 * rules had no way to hear these before: the form never asked for them, so every
 * category that depends on one could only ever answer "need more input".
 *
 * Every value stays editable, because it is the student's claim and not the
 * system's. Where they change a value the document printed, the document's figure
 * is shown beside theirs, and the server's comparison flags the difference for the
 * reviewer rather than correcting either side (design rules §3, Stage A).
 */

import type { AchievementIn } from "../api/types";
import { documentTypeLabel } from "../plain";
import type { AnswerKey, NumberKey, ReadValue, ReadValues } from "./claimValues";

type ChoiceKey = "seeks_duty_leave" | "seeks_full_course_equivalence";

type Field =
  | { kind: "number"; key: NumberKey; label: string; step: number }
  | { kind: "answer"; key: AnswerKey; label: string }
  | { kind: "choice"; key: ChoiceKey; label: string; yes: string; no: string };

/* Only what the rule engine reads for each category. A field no rule reads would
   be a question asked for nothing. */
const FIELDS: Record<string, Field[]> = {
  internship_beyond_curriculum: [
    { kind: "number", key: "stipend_amount_inr", label: "Stipend per month (₹)", step: 1 },
    { kind: "number", key: "duration_months", label: "Duration (months)", step: 0.1 },
    { kind: "choice", key: "seeks_duty_leave", label: "Duty leave as well?", yes: "Yes", no: "No" },
  ],
  projects: [
    { kind: "choice", key: "seeks_duty_leave", label: "Duty leave as well?", yes: "Yes", no: "No" },
  ],
  revenue_generation: [
    { kind: "number", key: "revenue_amount_inr", label: "Revenue earned (₹)", step: 1 },
    { kind: "answer", key: "is_family_business_income", label: "Family business income?" },
    { kind: "answer", key: "end_term_exam_appeared", label: "Sitting the end-term exam?" },
  ],
  community_service: [
    { kind: "number", key: "community_service_hours", label: "Hours served", step: 1 },
    { kind: "answer", key: "organization_has_80g_registration", label: "Organisation 80G-registered?" },
    { kind: "answer", key: "has_geotagged_evidence", label: "Geo-tagged photographs?" },
  ],
  nptel_mooc: [
    {
      kind: "choice",
      key: "seeks_full_course_equivalence",
      label: "Which benefit?",
      yes: "Complete course equivalence",
      no: "Partial equivalence",
    },
  ],
  duty_leave: [
    { kind: "number", key: "duty_leave_days_requested", label: "Days requested", step: 0.5 },
    { kind: "answer", key: "is_competitive_exam", label: "For a competitive exam?" },
  ],
  /* The Manual publishes one document list for an examination and another for
     any other activity (docs/criteria.md §10); this answer picks between them,
     and until it is given both are shown. */
  attendance_benefit_10_percent: [
    { kind: "answer", key: "is_competitive_exam", label: "For a competitive exam?" },
  ],
};

const ANSWERS = [
  { value: "", label: "Not stated" },
  { value: "true", label: "Yes" },
  { value: "false", label: "No" },
];

export function ClaimDetails({
  achievement,
  claim,
  read,
  labels,
  onChange,
}: {
  /* What the student entered themselves - `undefined` where they have not. */
  achievement: AchievementIn;
  /* What is evaluated: their answers, with read values filling the rest. */
  claim: AchievementIn;
  read: ReadValues;
  /* Checklist row labels, to say which document a value came from. */
  labels: Record<string, string>;
  onChange: (next: AchievementIn) => void;
}) {
  const fields = FIELDS[claim.category];
  if (!fields) return null;

  const sourceOf = (entry: ReadValue) =>
    labels[entry.row] ?? documentTypeLabel(entry.documentType);

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Details for this claim</h2>
      </header>
      <div className="details__grid">
        {fields.map((field) => {
          const entry = field.kind === "choice" ? undefined : read[field.key];
          const own = achievement[field.key] !== undefined;
          const note = !entry
            ? ""
            : !own
              ? `Read from ${sourceOf(entry)}`
              : claim[field.key] !== entry.value
                ? `${sourceOf(entry)} says ${String(entry.value)}`
                : `Matches ${sourceOf(entry)}`;

          if (field.kind === "number") {
            const value = claim[field.key];
            return (
              <label key={field.key} className="field">
                <span className="field__label">{field.label}</span>
                <input
                  className="field__input"
                  type="number"
                  min={0}
                  step={field.step}
                  value={value === null || value === undefined ? "" : String(value)}
                  placeholder="not supplied"
                  onChange={(event) =>
                    onChange({
                      ...achievement,
                      [field.key]: event.target.value === "" ? null : Number(event.target.value),
                    })
                  }
                />
                {note && <span className="field__note field__note--read">{note}</span>}
              </label>
            );
          }

          if (field.kind === "answer") {
            const value = claim[field.key];
            return (
              <label key={field.key} className="field">
                <span className="field__label">{field.label}</span>
                <select
                  className="field__input"
                  value={value === null || value === undefined ? "" : String(value)}
                  onChange={(event) =>
                    onChange({
                      ...achievement,
                      [field.key]: event.target.value === "" ? null : event.target.value === "true",
                    })
                  }
                >
                  {ANSWERS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                {note && <span className="field__note field__note--read">{note}</span>}
              </label>
            );
          }

          return (
            <label key={field.key} className="field">
              <span className="field__label">{field.label}</span>
              <select
                className="field__input"
                value={claim[field.key] ? "true" : "false"}
                onChange={(event) =>
                  onChange({ ...achievement, [field.key]: event.target.value === "true" })
                }
              >
                <option value="true">{field.yes}</option>
                <option value="false">{field.no}</option>
              </select>
            </label>
          );
        })}
      </div>
    </section>
  );
}
