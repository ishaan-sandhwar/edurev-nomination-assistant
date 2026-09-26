/* The student's academic standing, collected in the rail.
 *
 * Every numeric field can be left blank, and blank is a real answer — the engine
 * reports it as "more information needed", never as ineligible. An empty field is
 * therefore marked in the accent colour rather than treated as a validation
 * error, which is the four-state model showing up in the form itself.
 *
 * Since 26 September 2026 a blank figure that a category's published bar reads -
 * the CGPA for Grade Upgradation, say - stops a nomination under that category
 * until it is filled in (src/eligibility/gate.py). Left blank it would otherwise
 * walk straight past the bar.
 */

import type { ProfileIn } from "../api/types";

const TRISTATE = [
  { value: "", label: "Not supplied" },
  { value: "true", label: "Yes" },
  { value: "false", label: "No" },
];

interface ProfileFormProps {
  profile: ProfileIn;
  onChange: (next: ProfileIn) => void;
}

export function ProfileForm({ profile, onChange }: ProfileFormProps) {
  const set = <K extends keyof ProfileIn>(key: K, value: ProfileIn[K]) =>
    onChange({ ...profile, [key]: value });

  const numberField = (
    key: keyof ProfileIn,
    label: string,
    attributes: { min?: number; max?: number; step?: number } = {},
  ) => {
    const raw = profile[key];
    const empty = raw === null || raw === undefined || raw === "";
    return (
      <label className="field">
        <span className="field__label">{label}</span>
        <input
          type="number"
          value={empty ? "" : String(raw)}
          data-empty={empty}
          placeholder="not supplied"
          {...attributes}
          onChange={(event) =>
            set(key, event.target.value === "" ? null : (Number(event.target.value) as never))
          }
        />
      </label>
    );
  };

  const tristateField = (key: keyof ProfileIn, label: string) => (
    <label className="field">
      <span className="field__label">{label}</span>
      <select
        value={profile[key] === null || profile[key] === undefined ? "" : String(profile[key])}
        onChange={(event) =>
          set(key, (event.target.value === "" ? null : event.target.value === "true") as never)
        }
      >
        {TRISTATE.map((option) => (
          <option key={option.label} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <div>

      {/* The pseudonymous handle used to be typed here. It is not: the student
          signed in with it, the session already carries it, and StudentPortal
          stamps it onto every prepare call. A field asking someone to re-enter
          the identifier they signed in as is a field that can only disagree with
          the session. */}
      {/* Paired two to a row rather than stacked. Eight full-width fields made a
          column tall enough that the panels beside it ran out first, leaving the
          rest of the page with an empty gutter down one side - and made a short
          form look like a long one before a student had read a single label.
          The two attendance labels are shortened for the same reason; the note
          below still says why there are two of them. */}
      <div className="rail__grid">
        {numberField("cgpa", "CGPA", { min: 0, max: 10, step: 0.01 })}
        {numberField("year_of_study", "Year of study", { min: 1, max: 6, step: 1 })}
        {numberField("attendance_excluding_bonus", "Attendance % (no bonus)", {
          min: 0,
          max: 100,
          step: 0.1,
        })}
        {numberField(
          "attendance_excluding_bonus_and_duty_leave",
          "Attendance % (no bonus or duty leave)",
          { min: 0, max: 100, step: 0.1 },
        )}
        {numberField("current_term_number", "Current term", { min: 1, max: 12, step: 1 })}
        {numberField("active_backlogs", "Active backlogs", { min: 0, max: 40, step: 1 })}
        {numberField("passport_valid_months_beyond_stay", "Passport validity (months)", {
          min: 0,
          max: 120,
          step: 1,
        })}
        {tristateField("has_indiscipline_record", "Indiscipline record")}
      </div>

      <p className="rail__note">
        Two attendance figures are asked for because different benefits use
        different ones. A benefit that checks one of these figures needs it
        filled in before you can apply for it; the rest can stay blank.
      </p>
    </div>
  );
}
