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
import type { DocumentRequirement, Packet } from "../api/types";
import { MAX_DESCRIPTION, OTHER_DOCUMENT, addedByStudent } from "../extraDocument";
import { InfoButton } from "./InfoButton";
import { ViewPage, type PageSource } from "./PageView";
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
  /* Where the file can be shown back from, so the student can check it is the
     page they meant. Absent when there is no copy to show. */
  page?: PageSource;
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
  extra,
  added = [],
}: {
  packet: Packet;
  /* Given only where a student is preparing their own packet. The reviewer's
     copy is read-only: what the student attached is not theirs to change. */
  onAttach?: (code: string, file: File) => Promise<void>;
  onDetach?: (code: string) => void;
  /* What was uploaded on each row, for the student's own screen. */
  attachments?: Record<string, RowAttachment>;
  /* The student's own extra document: what they say it is, and how to change it. */
  extra?: { label: string; onLabel: (text: string) => void };
  /* On the reviewer's copy: documents the student added beyond the checklist. */
  added?: { label: string }[];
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
  const attachable = onAttach !== undefined;

  /* The right-hand side of a row: the file and Remove, the upload, or - on the
     reviewer's read-only copy - where the row stands. */
  const control = (code: string, attachment: RowAttachment | undefined, state: UploadState) =>
    attachable && attachment ? (
      <span className="doc__attached">
        <span className="doc__state" data-state={state}>
          {state === "read" ? "read" : "attached"}
        </span>
        <span className="doc__file" title={attachment.name}>
          {attachment.name}
        </span>
        {attachment.page && (
          <ViewPage source={attachment.page} title={attachment.name} className="doc__view" />
        )}
        {onDetach && (
          <button type="button" className="doc__remove" onClick={() => onDetach(code)}>
            Remove
          </button>
        )}
      </span>
    ) : attachable ? (
      <label className="doc__attach" data-busy={busyCode === code}>
        <input
          type="file"
          accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
          disabled={busyCode !== null}
          onChange={async (event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (!file) return;
            setBusyCode(code);
            try {
              await onAttach?.(code, file);
            } finally {
              setBusyCode(null);
            }
          }}
        />
        <span>{busyCode === code ? "Reading…" : "Upload"}</span>
      </label>
    ) : (
      /* Never the same mark for both. "Read" is this system's reading of a file;
         "attached by student" is the student saying which row a file answers, and
         rendering them alike would present an assignment as a finding. */
      <span className="doc__state" data-state={state}>
        {state === "read" ? "read" : state === "stated" ? "attached by student" : "not attached"}
      </span>
    );

  /* The extra row: never in the meter or the count above, because the
     University's checklist does not ask for it. A file on it is the student's
     assignment, so it is never shown as read. */
  const extraAttachment = attachments[OTHER_DOCUMENT];
  const extraState: UploadState = extraAttachment ? "stated" : "missing";
  const extraRows =
    attachable && extra ? (
      <li className="doc doc--extra" data-state={extraState}>
        <span className="doc__dot" data-state={extraState} aria-hidden="true" />
        <span className="doc__body">
          <span className="doc__name">
            Another document (optional)
            <InfoButton
              title="Another document"
              label="What this row is for"
              text="Anything that supports your claim and is not on the list above, such as a letter from the organisers. Say what it is. It is read like your other files, it is not counted in the checklist, and the Committee sees it marked as added by you."
            />
          </span>
          <input
            className="field__input doc__what"
            type="text"
            maxLength={MAX_DESCRIPTION}
            value={extra.label}
            aria-label="What the other document is"
            placeholder="What is it? For example: letter from the organisers"
            onChange={(event) => extra.onLabel(event.target.value)}
          />
        </span>
        {control(OTHER_DOCUMENT, extraAttachment, extraState)}
      </li>
    ) : (
      added.map((item, index) => (
        <li key={`added-${index}`} className="doc doc--extra" data-state="stated">
          <span className="doc__dot" data-state="stated" aria-hidden="true" />
          <span className="doc__body">
            <span className="doc__name">Another document</span>
            <span className="doc__note">{addedByStudent(item.label)}</span>
          </span>
          <span className="doc__state" data-state="stated">
            attached by student
          </span>
        </li>
      ))
    );
  const hasExtra = (attachable && extra !== undefined) || added.length > 0;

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
        <h2 className="panel__title">Documents to upload</h2>
        <span
          className={`chip ${
            meter.supplied.length === applicable ? "chip--met" : "chip--unknown"
          }`}
        >
          {meter.supplied.length} of {applicable}
        </span>
        {attachable && (
          <InfoButton
            title="Documents to upload"
            text="Upload each document on its own row. The name, photo, signature and roll number on it are read, so the Standing Committee can compare them."
          />
        )}
      </header>
      <div className="card">
        {applicable === 0 ? (
          <>
            <p className="empty">
              Nothing in this packet is a file. What it needs is under “From your record”.
            </p>
            {hasExtra && <ul className="docs">{extraRows}</ul>}
          </>
        ) : (
          <>
            <div className="meter" aria-label={`${percent}% complete`}>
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
                    <span className="doc__dot" data-state={state} aria-hidden="true" />
                    {/* The name, and what to do about it. Where the requirement
                        comes from and when it applies are one click away: the
                        same honesty, without a paragraph under every row. */}
                    <span className="doc__body">
                      <span className="doc__name">
                        {document.label}
                        <InfoButton
                          title={document.label}
                          label="Why this is asked for"
                          text={[
                            `${PROVENANCE_LABELS[document.provenance]}.`,
                            document.condition ? `Applies when ${document.condition}.` : "",
                          ]
                            .filter(Boolean)
                            .join("\n")}
                        />
                      </span>
                      {check && <span className="doc__note doc__note--check">{check}</span>}
                    </span>
                    {control(document.code, attachment, state)}
                  </li>
                );
              })}
              {hasExtra && extraRows}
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
        <InfoButton
          title="From your record"
          text="You state these and the Standing Committee confirms them in UMS. This portal does not read UMS, and a figure you state is not treated as checked."
        />
      </header>

      {stated.length > 0 && (
        <ul className="reqlist">
          {stated.map((item) => (
            <li key={item.code}>
              <span className="reqlist__label">
                {item.label}
                <InfoButton title={item.label} text={item.note} />
              </span>
            </li>
          ))}
        </ul>
      )}

      {pending.length > 0 && (
        <>
          <p className="reqlist__heading">Later - not counted as missing</p>
          <ul className="reqlist reqlist--pending">
            {pending.map((item) => (
              <li key={item.code}>
                <span className="reqlist__label">
                  {item.label}
                  <InfoButton title={item.label} text={item.note} />
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
