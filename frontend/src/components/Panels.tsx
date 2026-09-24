/* The document packet, the course suggestions, and the committee worklist.
 *
 * Each panel carries the honesty the domain modules already enforce: a checklist
 * entry shows where its requirement came from, and a course suggestion says
 * whether the number behind it may be reported at all. Neither is decoration —
 * hiding either would misrepresent how much the system actually knows.
 *
 * `ReviewWorklist` used to live here and is gone. It listed every document the
 * student had not attached yet, which the packet meter above already counts and
 * which is the student's to act on rather than a reviewer's to confirm. What a
 * reviewer confirms is now `portals/Checks.tsx`, which is tickable and whose ticks
 * are recorded so the Category Incharge reads them instead of repeating the work.
 */

import { useState } from "react";
import type { DocumentRequirement, Mapping, Packet } from "../api/types";
import "./Panels.css";

/* Where a required document comes from, in the student's words. */
const PROVENANCE_LABELS: Record<DocumentRequirement["provenance"], string> = {
  published: "In the Manual",
  derived: "Follows from the rules",
  provisional: "Usually asked for",
};

/* Which of the three states an upload requirement is in.
 *
 * `read` is a file Stage A typed and matched to this requirement. `stated` is a
 * file the student uploaded against the row because nothing here can type it —
 * the same weight in the count, never the same weight on the screen. `missing` is
 * neither. */
type UploadState = "read" | "stated" | "missing";

/* The file a student uploaded on one row, and the checklist codes its reading
   answered - which is how the row tells a confirmed file from one it could not
   confirm, or from one that reads like a different document altogether. */
export interface RowAttachment {
  name: string;
  readsAs: string[];
}

/* A packet saved with a nomination is whatever the build of the day wrote, and
 * the reviewer portal renders it verbatim months later. A draft saved before the
 * upload meter existed carries `supplied` and `missing` and none of the fields
 * below, so reading them directly is how the reviewer's screen goes blank on an
 * old nomination.
 *
 * Everything is therefore recomputed from what such a payload does have. The
 * fallback is the honest one: before the student could mark a requirement, every
 * supplied entry was a document the system read, so `stated` is empty and the
 * meter counts the uploads among them.
 */
function readMeter(packet: Packet) {
  const stored = packet as Partial<Packet>;
  const uploads = (items: DocumentRequirement[]) => items.filter((item) => item.is_upload);
  const required =
    stored.upload_required ?? uploads([...packet.supplied, ...packet.missing]);
  const supplied = stored.upload_supplied ?? uploads(packet.supplied);
  return {
    read: stored.read ?? packet.supplied,
    stated: stored.stated ?? [],
    required,
    supplied,
    /* 1.0 with nothing to upload, never 0.0: a packet decided on the academic
       record alone is complete, not empty. */
    ratio: stored.upload_ratio ?? (required.length ? supplied.length / required.length : 1),
  };
}

export function DocumentPacket({
  packet,
  onAttach,
  onDetach,
  attachments = {},
}: {
  packet: Packet;
  /* Given only where a student is preparing their own packet. The reviewer's
     copy is read-only: what the student attached is not theirs to change. */
  onAttach?: (code: string, file: File) => Promise<void>;
  onDetach?: (code: string) => void;
  /* What was uploaded on each row, for the student's own screen. */
  attachments?: Record<string, RowAttachment>;
}) {
  const [busyCode, setBusyCode] = useState<string | null>(null);
  /* The bar counts uploads and nothing else. It used to divide by every
     applicable requirement, which put a ceiling under 100 % on every category
     even with every readable document read perfectly — 0 % on RPL, Semester
     Abroad and the Attendance Benefit, 25 % on Projects, 29 % on Revenue, 50 %
     on NPTEL — because twenty of the forty-odd checklist codes have no document
     type and no upload could ever tick them. A bar that cannot be filled reads
     as "you have done nothing", which is the discouragement design rules §2
     rule 7 forbids. What is not a file is listed under `RecordEvidence`
     instead, where it is reported and not scored. */
  const meter = readMeter(packet);
  const readCodes = new Set(meter.read.map((item) => item.code));
  const statedCodes = new Set(meter.stated.map((item) => item.code));
  const stateOf = (document: DocumentRequirement): UploadState =>
    readCodes.has(document.code)
      ? "read"
      : statedCodes.has(document.code)
        ? "stated"
        : "missing";

  const labels = new Map(meter.required.map((item) => [item.code, item.label]));
  const applicable = meter.required.length;
  const percent = Math.round(meter.ratio * 100);

  return (
    <section className="panel">
      {/* This panel had no name. Every sibling states what it is - "Pages",
          "What the documents say", "Who this is" - and this one rendered as a
          bare meter above a list at the foot of the page, which reads as debris
          rather than as the checklist it is.

          No lede, though. The paragraph that stood here explained what the
          provenance tags mean, which the tags themselves already say in a few words
          each (PROVENANCE_LABELS). Three lines of prose to gloss three labels is
          the criteria sheet leaking back onto the screen. */}
      <header className="panel__head">
        <h2 className="panel__title">What the packet needs</h2>
        <span
          className={`chip ${
            meter.supplied.length === applicable ? "chip--met" : "chip--unknown"
          }`}
        >
          {meter.supplied.length} of {applicable} files
        </span>
      </header>
      <div className="card">
        {applicable === 0 ? (
          <p className="empty">
            Nothing in this packet is a file. What it needs is under “From your record”.
          </p>
        ) : (
          <>
            <div className="packet-ai-banner">
              <div className="packet-ai-banner__icon">⚡</div>
              <div className="packet-ai-banner__content">
                <div className="packet-ai-banner__title">We read your documents</div>
                <div className="packet-ai-banner__desc">
                  Upload each document on its row below. We read the name, photo, signature and
                  roll number on it, so the Standing Committee can compare them.
                </div>
              </div>
            </div>

            <div className="meter">
              <div className="meter__line">
                <span className="meter__percent">{percent}% complete</span>
              </div>
              <div className="meter__track">
                <i className="meter__fill" style={{ width: `${percent}%` }} />
              </div>
            </div>

            <ul className="docs">
              {meter.required.map((document) => {
                const state = stateOf(document);
                /* Every row takes its own upload, read the moment the file is
                   chosen. Students used to be asked for one merged PDF and a
                   drop zone to put it in; nobody wants to build that file, and the
                   row a file is uploaded on already says what it is meant to be.
                   The reading then confirms it, or says what it looks like
                   instead. (Until 14 September 2026 the rows no classifier types
                   had an "I have this" tick, which gave a reviewer nothing to open.) */
                const attachable = onAttach !== undefined;
                const attachment = attachments[document.code];
                const readsElse = attachment?.readsAs.find(
                  (code) => code !== document.code && labels.has(code),
                );
                const check = !attachment
                  ? ""
                  : readsElse
                    ? `Reads like “${labels.get(readsElse)}” — check this is the right file.`
                    : document.is_machine_readable && !attachment.readsAs.includes(document.code)
                      ? "Not recognised automatically. A reviewer will read it."
                      : "";
                return (
                  <li key={document.code} className="doc" data-state={state}>
                    <span className="doc__prov" data-prov={document.provenance}>
                      {PROVENANCE_LABELS[document.provenance]}
                    </span>
                    {/* The document's name and whether it is published, and no
                        more. The explanation of why an item is provisional
                        belongs in the criteria sheet the University issues, not
                        restated beside every row; the provenance tag already
                        says which kind it is. */}
                    <span className="doc__body">
                      <span className="doc__name">{document.label}</span>
                      {document.condition && (
                        <span className="doc__note">Applies when {document.condition}</span>
                      )}
                      {check && <span className="doc__note doc__note--check">{check}</span>}
                    </span>
                    {attachable && attachment ? (
                      <span className="doc__attached">
                        <span className="doc__state" data-state={state}>
                          {state === "read" ? "read" : "attached"}
                        </span>
                        <span className="doc__file" title={attachment.name}>
                          {attachment.name}
                        </span>
                        {onDetach && (
                          <button
                            type="button"
                            className="doc__remove"
                            onClick={() => onDetach(document.code)}
                          >
                            Remove
                          </button>
                        )}
                      </span>
                    ) : attachable ? (
                      <label className="doc__attach" data-busy={busyCode === document.code}>
                        <input
                          type="file"
                          accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
                          disabled={busyCode !== null}
                          onChange={async (event) => {
                            const file = event.target.files?.[0];
                            event.target.value = "";
                            if (!file) return;
                            setBusyCode(document.code);
                            try {
                              await onAttach?.(document.code, file);
                            } finally {
                              setBusyCode(null);
                            }
                          }}
                        />
                        <span>{busyCode === document.code ? "Reading…" : "Upload & Scan 📤"}</span>
                      </label>
                    ) : (
                      /* Never the same mark for both. "Read" is this system's
                         reading of a file; "attached by student" is the student
                         saying which row a file answers, and rendering them alike
                         would present an assignment as a finding. */
                      <span className="doc__state" data-state={state}>
                        {state === "read"
                          ? "read"
                          : state === "stated"
                            ? "attached by student"
                            : "not attached"}
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </div>
    </section>
  );
}

/* What the student states, and what nobody can supply yet.
 *
 * Kept out of the packet meter because neither is a file: a CGPA is typed into
 * the form and confirmed against UMS by the Committee, and an examination sat
 * after acceptance cannot exist yet. Both are reported here and neither is
 * scored. It sits beside the packet and is mounted by both portals, so the
 * reviewer reads exactly the list the student was shown.
 */
export function RecordEvidence({
  stated,
  pending,
}: {
  stated: DocumentRequirement[];
  pending: DocumentRequirement[];
}) {
  if (stated.length === 0 && pending.length === 0) return null;
  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">From your record</h2>
      </header>

      {stated.length > 0 && (
        <>
          <p className="fineprint">
            You state these; the Standing Committee confirms them against UMS. This
            system does not read UMS and does not treat a stated value as verified.
          </p>
          <ul className="reqlist">
            {stated.map((item) => (
              <li key={item.code}>
                <span className="reqlist__label">{item.label}</span>
                {item.note && <span className="reqlist__note">{item.note}</span>}
              </li>
            ))}
          </ul>
        </>
      )}

      {pending.length > 0 && (
        <>
          <p className="fineprint">Cannot be supplied yet. Not counted as missing.</p>
          <ul className="reqlist reqlist--pending">
            {pending.map((item) => (
              <li key={item.code}>
                <span className="reqlist__label">{item.label}</span>
                {item.note && <span className="reqlist__note">{item.note}</span>}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

export function CourseMapping({ mapping }: { mapping: Mapping | null }) {
  if (!mapping) return null;

  return (
    /* A titled panel like everything around it. It used to be a bare fragment,
       so its opening sentence sat on the page with no heading over it and read
       as a caption for whatever happened to be above - which was the document
       checklist, a panel about something else entirely. */
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Suggested courses</h2>
        {/* The reportability caveat belongs where every other panel puts its
            status. It is not dropped: presenting scores measured against a
            catalogue of titles as a result is the misreporting design rules §13
            exists to prevent. The technical reasons stay in the API (blocking_reasons). */}
        {!mapping.reportable && (
          <span
            className="chip chip--unknown"
            title="Course matching is still being set up, so these are suggestions only."
          >
            suggestions only
          </span>
        )}
      </header>

      <p className="lede">
        Courses ranked by how much of their syllabus the achievement covers. These are
        suggestions for the Head of School, who decides the mapping.
      </p>

      <div className="card">

        {mapping.matches.length === 0 ? (
          <p className="empty">
            Add a title or description to the achievement and suggestions appear here.
          </p>
        ) : (
          mapping.matches.map((match) => (
            <div className="match" key={`${match.rank}-${match.course_code}`}>
              <div className="match__line">
                <span className="match__code">{match.course_code}</span>
                <span className="match__title">{match.title}</span>
              </div>
              <div className="match__bar">
                <i style={{ width: `${Math.min(match.score * 100, 100)}%` }} />
              </div>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
