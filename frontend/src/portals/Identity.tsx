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
import type { Identity, RecordMatch } from "../api/types";
import { InfoButton } from "../components/InfoButton";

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
  photo?: string;
  recordMatch?: RecordMatch;
}

export function IdentityPanel({ identity, cgpa, attendance, photo, recordMatch }: PanelProps) {
  if (!identity.is_supplied) {
    return (
      <section className="panel who--none">
        <p className="notice notice--unknown">
          <strong>No name or registration number given.</strong> Ask the student, or find
          them from the documents, before deciding.
        </p>
      </section>
    );
  }

  const effectivePhoto = identity.photo || photo;
  /* The record's own photograph, through the same seam as the rest of the record:
     empty until that seam reads UMS (his ask, 6 October 2026). */
  const recordPhoto = recordMatch?.photo;

  /* Every badge names the record it compared against. Until the Division grants a
     UMS read that is the sample record this prototype holds, and a badge saying
     "UMS" over it would tell a reviewer a check had been done that had not. The
     server flips record_source when the seam reads UMS; nothing here changes. */
  const onUms = recordMatch?.record_source === "ums";
  const recordName = onUms ? "UMS" : "the sample record";
  const compared = Boolean(recordMatch && !recordMatch.summary.no_record_available);
  const differs = compared ? recordMatch!.fields.filter((item) => item.outcome === "differs") : [];
  const allMatch = compared && differs.length === 0 && recordMatch!.summary.matched === recordMatch!.summary.total;

  const chip = allMatch
    ? { tone: "met", text: onUms ? "Matches UMS" : "Matches the sample record" }
    : differs.length > 0
      ? { tone: "unknown", text: `Differs from ${recordName}` }
      : { tone: "pending", text: "Stated by the student" };

  const about = [identity.programme, identity.school].filter((part) => part && part.trim()).join(" · ");

  return (
    <section className="panel who-card">
      <div className="who-card__top">
        <div className="who-card__faces">
          <figure className="who-card__face" title={recordPhoto ? undefined : "Shows once the portal reads UMS"}>
            {recordPhoto ? (
              <img className="avatar" src={recordPhoto} alt="" />
            ) : (
              <span className="avatar avatar--empty avatar--waiting" aria-hidden="true">
                UMS
              </span>
            )}
            <figcaption>{onUms || !recordPhoto ? "UMS" : "Record"}</figcaption>
          </figure>
          <figure className="who-card__face">
            {effectivePhoto ? (
              <img className="avatar" src={effectivePhoto} alt="" />
            ) : (
              <span className="avatar avatar--empty" aria-hidden="true">
                {identity.display_name.slice(0, 1).toUpperCase()}
              </span>
            )}
            <figcaption>{identity.photo ? "Student" : effectivePhoto ? "Document" : "No photo"}</figcaption>
          </figure>
        </div>
        <div className="who-card__name">
          <h2>{identity.display_name}</h2>
          <p>
            {identity.registration_number || "No registration number"}
            {about && <span> · {about}</span>}
          </p>
        </div>
        <span className={`chip chip--${chip.tone}`}>{chip.text}</span>
      </div>

      <div className="who-card__strip">
        {cgpa && (
          <span className="who-card__stat">
            <b>{cgpa}</b> CGPA
          </span>
        )}
        {attendance && (
          <span className="who-card__stat">
            <b>{attendance}</b> attendance
          </span>
        )}
        {identity.email && (
          <a className="who-card__link" href={`mailto:${identity.email}`}>
            Email
          </a>
        )}
        {identity.phone && (
          <a className="who-card__link" href={`tel:${identity.phone.replace(/\s+/g, "")}`}>
            Call
          </a>
        )}
        <InfoButton
          title="About these details"
          text={[
            "The student typed these details. This portal never reads UMS, so confirm anything that matters there.",
            allMatch
              ? `They match ${recordName}.`
              : differs.length > 0
                ? `Some differ from ${recordName}, shown below.`
                : "",
            effectivePhoto && !identity.photo ? "The photo was read from an uploaded document." : "",
            recordPhoto
              ? "The first photo is the University's own; compare the faces."
              : "The University's own photo shows first once the portal reads UMS.",
          ]
            .filter(Boolean)
            .join("\n")}
        />
      </div>

      {differs.length > 0 && (
        <ul className="who-card__differs">
          {differs.map((item) => (
            <li key={item.field}>
              <b>{item.label}:</b> student says {item.stated || "nothing"}, {recordName} has{" "}
              {item.on_record || "nothing"}
            </li>
          ))}
        </ul>
      )}

      {identity.missing.length > 0 && (
        <p className="who-card__missing">Not given: {identity.missing.join(", ")}</p>
      )}
    </section>
  );
}
