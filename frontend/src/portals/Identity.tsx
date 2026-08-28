/* Who the student is — the form they fill, and the panel a reviewer reads.
 *
 * Both live here because they are two views of one small set of fields, and
 * keeping them together is what stops the panel drifting into showing something
 * the form never asked for.
 *
 * The rule that shapes both: **this system never reads UMS.** Everything here is
 * stated by the student about themselves. So the form says so, the panel says so
 * on every field, and the reviewer is handed a named list of what to confirm
 * rather than a general instruction to go and check. A reviewer's time should go
 * on deciding, not on working out what to look up (design rules §11).
 *
 * What is deliberately absent: any history about the person. No previous
 * nominations, no past rejections, no counts. design rules §2 rule 8 keeps flags
 * attached to documents rather than to people, and a panel listing someone's
 * earlier refusals beside a pending one is precisely the dossier that rule
 * exists to prevent.
 */

import { useRef, useState } from "react";
import { ApiError, uploadPhoto } from "../api/client";
import type { Identity } from "../api/types";

const FIELDS: { key: keyof Identity; label: string; type: string; hint?: string }[] = [
  { key: "full_name", label: "Full name", type: "text" },
  { key: "registration_number", label: "Registration number", type: "text" },
  { key: "programme", label: "Programme", type: "text", hint: "e.g. B.Tech CSE (AI & ML)" },
  { key: "school", label: "School", type: "text" },
  { key: "email", label: "Email", type: "email" },
  { key: "phone", label: "Phone", type: "tel" },
];

/* ------------------------------------------------------------------- form */

interface FormProps {
  identity: Identity;
  onChange: (next: Identity) => void;
}

export function IdentityForm({ identity, onChange }: FormProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  async function takePhoto(files: FileList | null): Promise<void> {
    if (!files || files.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const result = await uploadPhoto(files[0]);
      onChange({ ...identity, photo: result.photo });
      setNote(result.note);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That image could not be read.");
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">About you</h2>
      </header>
      <p className="fineprint">
        Filled in from a worked example so you can see the rest of the screen — edit
        anything that is not yours. The Standing Committee sees this beside your
        nomination. Nothing here is read from UMS; the committee confirms it there.
      </p>

      <div className="idform">
        <div className="idform__photo">
          {identity.photo ? (
            <img className="avatar" src={identity.photo} alt="" />
          ) : (
            <div className="avatar avatar--empty" aria-hidden="true">
              ?
            </div>
          )}
          <label className="button button--quiet">
            <input
              ref={input}
              type="file"
              accept=".jpg,.jpeg,.png,image/jpeg,image/png"
              onChange={(event) => takePhoto(event.target.files)}
              disabled={busy}
              hidden
            />
            {busy ? "Reading…" : identity.photo ? "Replace photo" : "Add photo"}
          </label>
          {identity.photo && (
            <button
              className="button button--quiet"
              type="button"
              onClick={() => onChange({ ...identity, photo: "" })}
            >
              Remove
            </button>
          )}
        </div>

        <div className="idform__fields">
          {FIELDS.map((field) => (
            <label className="field" key={field.key}>
              <span className="field__label">{field.label}</span>
              <input
                className="field__input"
                type={field.type}
                value={String(identity[field.key] ?? "")}
                onChange={(event) => onChange({ ...identity, [field.key]: event.target.value })}
              />
              {field.hint && <span className="field__note">{field.hint}</span>}
            </label>
          ))}
        </div>
      </div>

      {error && <p className="notice notice--gap">{error}</p>}
      {note && !error && <p className="fineprint">{note}</p>}
    </section>
  );
}

/* ------------------------------------------------------------------ panel */

interface PanelProps {
  identity: Identity;
  cgpa?: string;
  attendance?: string;
}

export function IdentityPanel({ identity, cgpa, attendance }: PanelProps) {
  if (!identity.is_supplied) {
    return (
      <section className="panel">
        <header className="panel__head">
          <h2 className="panel__title">Who this is</h2>
        </header>
        <p className="notice notice--unknown">
          The student has not stated who they are on this nomination. You will need to
          ask them, or identify them from the documents, before deciding.
        </p>
      </section>
    );
  }

  const rows = FIELDS.filter((field) => String(identity[field.key] ?? "").trim());

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Who this is</h2>
        <span className="chip chip--unknown">stated, not verified</span>
      </header>

      <div className="who">
        {identity.photo ? (
          <img className="avatar avatar--lg" src={identity.photo} alt="" />
        ) : (
          <div className="avatar avatar--lg avatar--empty" aria-hidden="true">
            {identity.display_name.slice(0, 1).toUpperCase()}
          </div>
        )}

        <dl className="who__facts">
          {rows.map((field) => {
            const value = String(identity[field.key]);
            return (
              <div className="who__row" key={field.key}>
                <dt>{field.label}</dt>
                <dd>
                  {field.key === "email" ? (
                    <a href={`mailto:${value}`}>{value}</a>
                  ) : field.key === "phone" ? (
                    <a href={`tel:${value.replace(/\s+/g, "")}`}>{value}</a>
                  ) : (
                    value
                  )}
                </dd>
              </div>
            );
          })}
          {cgpa && (
            <div className="who__row">
              <dt>CGPA</dt>
              <dd>{cgpa}</dd>
            </div>
          )}
          {attendance && (
            <div className="who__row">
              <dt>Attendance</dt>
              <dd>{attendance}</dd>
            </div>
          )}
        </dl>
      </div>

      {identity.missing.length > 0 && (
        <p className="notice notice--unknown">
          Not stated: {identity.missing.join(", ")}. You will have to ask for these.
        </p>
      )}

      {/* The list of things to confirm used to be repeated here. It now lives in
          the "To verify" column beside this panel, where it is tickable and where
          what has already been confirmed is recorded. Two copies of the same list
          on one screen is one copy a reviewer has to reconcile. */}
      <p className="fineprint">
        Stated by the student. This system does not read UMS and has checked none of
        it — the column beside this is where you record what you confirmed.
      </p>
    </section>
  );
}
