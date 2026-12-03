/* The pages of a nomination, opened in place.
 *
 * One card per page: a small picture of it, and the four or five things a
 * reviewer checks first - whose name is on it, what it is for, who gave it, when,
 * and its certificate ID. Everything else read off the page (an exam's cities, a
 * fee receipt's reference, a date of birth) is one click away in "All details",
 * and the page itself opens full size. Nothing here is a verdict: a value is what
 * the page says, and "Not on the page" is said plainly rather than filled in.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Overlay } from "./Overlay";
import { PageFrame } from "./PageView";
import { ApiError, listEvidence, openEvidence } from "../api/client";
import type {
  CandidateDossier,
  EvidenceDocument,
  ExtractedField,
  ExtractionResult,
  Identity,
  VisualAssets,
} from "../api/types";
import { OTHER_DOCUMENT, addedByStudent } from "../extraDocument";
import { documentTypeLabel, fieldLabel, fieldValue, fileName } from "../plain";
import "./EvidenceViewer.css";

/* Words of a name, lower-cased, without punctuation or honorifics. */
function nameWords(name: string): string[] {
  const honorifics = new Set(["mr", "mrs", "ms", "miss", "dr", "prof", "shri", "smt", "kumari"]);
  return name
    .toLowerCase()
    .replace(/[^\p{L}\s]/gu, " ")
    .split(/\s+/)
    .filter((word) => word && !honorifics.has(word));
}

/* The same person's name, written the same way or in another order or case.
   The shorter name must carry at least two words, all of them in the longer one:
   a first name alone ("Ishaan") is not enough to say two names are the same. */
function sameName(stated: string, printed: string): boolean {
  const left = nameWords(stated);
  const right = nameWords(printed);
  if (left.length === 0 || right.length === 0) return false;
  const [shorter, longer] = left.length <= right.length ? [left, right] : [right, left];
  if (shorter.length < 2) return false;
  const pool = new Set(longer);
  return shorter.every((word) => pool.has(word));
}

function readableSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function valueOf(fields: ExtractedField[], name: string): string {
  return fields.find((field) => field.name === name)?.value ?? "";
}

/* The few facts on the card, in the order a reviewer checks them. */
const CARD_FACTS: [string, string][] = [
  ["role", "For"],
  ["organization", "Given by"],
  ["verification_id", "Certificate ID"],
];

/* One labelled section of "All details", left out when the page had none of it. */
function Section({ title, rows }: { title: string; rows: [string, string | undefined][] }) {
  const shown = rows.filter(([, value]) => Boolean(value && value.trim()));
  if (shown.length === 0) return null;
  return (
    <section className="page-details__section">
      <h3>{title}</h3>
      <dl>
        {shown.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function AllDetails({
  fields,
  dossier,
  visuals,
}: {
  fields: ExtractedField[];
  dossier: CandidateDossier;
  visuals: VisualAssets;
}) {
  const exam = dossier.examination ?? {};
  const study = dossier.academic ?? {};
  const fee = dossier.payment ?? {};
  const person = dossier.identity ?? {};
  const printed = dossier.security ?? {};
  const read = fields.filter((field) => field.value && !field.category);
  return (
    <div className="page-details">
      {(visuals.candidate_photo || visuals.candidate_signature) && (
        <div className="page-details__pictures">
          {visuals.candidate_photo && (
            <figure>
              <img src={visuals.candidate_photo} alt="Photo on the page" />
              <figcaption>Photo on the page</figcaption>
            </figure>
          )}
          {visuals.candidate_signature && (
            <figure>
              <img src={visuals.candidate_signature} alt="Signature on the page" />
              <figcaption>Signature on the page</figcaption>
            </figure>
          )}
        </div>
      )}
      <Section
        title="On the page"
        rows={read.map((field) => [
          field.label || fieldLabel(field.name),
          `${fieldValue(field.name, field.value)}${field.needs_review ? "  (unclear - check the page)" : ""}`,
        ])}
      />
      <Section
        title="Exam"
        rows={[
          ["Exam", exam.exam_title],
          ["Paper", exam.paper],
          ["Held by", exam.organizing_institute],
          ["Zonal office", exam.zonal_office],
          ["Cities chosen", exam.exam_cities?.map((city) => city.replace(/City \d:\s*/, "")).join(", ")],
        ]}
      />
      <Section
        title="Studies"
        rows={[
          ["Degree", study.degree],
          ["Institution", study.institution],
          ["Status", study.graduated_status],
          ["Year", study.graduation_year],
        ]}
      />
      <Section
        title="Fee paid"
        rows={[
          ["Amount", fee.fee_amount],
          ["Paid for", fee.payment_for],
          ["Paid by", fee.payment_mode],
          ["Reference", fee.transaction_ref],
          ["Date", fee.transaction_date],
        ]}
      />
      <Section
        title="About the person"
        rows={[
          ["Name", person.full_name],
          ["Date of birth", person.dob],
          ["Gender", person.gender],
          ["Category", person.category],
          ["Nationality", person.nationality],
          ["Email", person.email],
          ["Mobile", person.mobile],
          ["Parent", [person.parent_name, person.parent_mobile].filter(Boolean).join(", ")],
          ["Address", person.address],
        ]}
      />
      <Section
        title="Other details"
        rows={Object.entries(dossier.attributes ?? {}).map(([key, value]) => [fieldLabel(key), value])}
      />
      <Section
        title="Printed codes (read, not checked)"
        rows={[
          ["Security code", printed.digital_fingerprint],
          ["e-Signature", printed.e_signature],
          ["Enrolment number", printed.enrollment_id],
          ["Zone", printed.zone_code],
        ]}
      />
    </div>
  );
}

interface EvidenceViewerProps {
  nominationId: string;
  readings?: ExtractionResult[];
  studentIdentity?: Identity | null;
  /* Opens everything read off the pages, on the reviewer's desk: the button sits
     with the documents it is about (his ask, 6 October 2026). */
  onWhatWasRead?: () => void;
}

export function EvidenceViewer({
  nominationId,
  readings,
  studentIdentity,
  onWhatWasRead,
}: EvidenceViewerProps) {
  const [documents, setDocuments] = useState<EvidenceDocument[]>([]);
  /* Until the list arrives nothing is known, so nothing is said about it: an
     empty list a moment early read "No pages are held" over a page that was. */
  const [listed, setListed] = useState(false);
  const [note, setNote] = useState("");
  const [selected, setSelected] = useState<EvidenceDocument | null>(null);
  const [source, setSource] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showPage, setShowPage] = useState(false);
  const [showDetails, setShowDetails] = useState(false);

  const objectUrl = useRef<string | null>(null);

  const release = useCallback(() => {
    if (objectUrl.current) {
      URL.revokeObjectURL(objectUrl.current);
      objectUrl.current = null;
    }
  }, []);

  const show = useCallback(
    async (item: EvidenceDocument, signal?: AbortSignal): Promise<void> => {
      setBusy(true);
      setError(null);
      try {
        const url = await openEvidence(nominationId, item.document_id, signal);
        if (signal?.aborted) {
          URL.revokeObjectURL(url);
          return;
        }
        release();
        objectUrl.current = url;
        setSource(url);
        setSelected(item);
      } catch (cause) {
        if (signal?.aborted) return;
        setError(cause instanceof ApiError ? cause.message : "That page could not be opened.");
      } finally {
        setBusy(false);
      }
    },
    [nominationId, release],
  );

  useEffect(() => {
    const controller = new AbortController();

    listEvidence(nominationId, controller.signal)
      .then((body) => {
        setDocuments(body.documents);
        setNote(body.note);
        setListed(true);
        setError(null);
        if (body.documents.length > 0) {
          return show(body.documents[0], controller.signal);
        }
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setError(cause instanceof ApiError ? cause.message : "The pages could not be listed.");
      });

    return () => {
      controller.abort();
      release();
    };
  }, [nominationId, release, show]);

  if (error && documents.length === 0) {
    return (
      <section className="panel">
        <h2 className="panel__title">Documents</h2>
        <p className="notice notice--gap">{error}</p>
      </section>
    );
  }

  const reading = selected
    ? readings?.find(
        (item) => item.document_id === selected.document_id || item.source_label === selected.label,
      )
    : undefined;
  const fields = reading?.fields ?? selected?.fields ?? [];
  const kind = reading?.document_type || selected?.document_type;
  const dossier: CandidateDossier = reading?.dossier || selected?.dossier || {};
  const visuals: VisualAssets = reading?.visual_assets || selected?.visual_assets || {};
  const stated = studentIdentity?.full_name || "";
  const printedName = dossier.identity?.full_name || valueOf(fields, "holder_name");
  const nameCheck = !printedName || !stated ? null : sameName(stated, printedName);
  const dates = [valueOf(fields, "start_date"), valueOf(fields, "end_date")].filter(Boolean);
  const facts = CARD_FACTS.map(([name, label]) => [label, valueOf(fields, name)] as const).filter(
    ([, value]) => value,
  );
  const detailCount = fields.filter((field) => field.value).length;
  const isPdf = selected?.media_type === "application/pdf";

  return (
    <section className="panel evidence-panel">
      <header className="panel__head">
        <h2 className="panel__title">Documents</h2>
        {documents.length > 1 && (
          <span className="chip">{documents.length} pages</span>
        )}
      </header>

      {!listed ? (
        <p className="readout__empty">Opening…</p>
      ) : documents.length === 0 ? (
        <p className="readout__empty">{note || "No pages are held for this nomination."}</p>
      ) : (
        <>
          {documents.length > 1 && (
            <ul className="viewer__tabs">
              {documents.map((item) => (
                <li key={item.document_id}>
                  <button
                    type="button"
                    className={`viewer__tab ${
                      selected?.document_id === item.document_id ? "viewer__tab--on" : ""
                    }`}
                    onClick={() => show(item)}
                    disabled={busy}
                  >
                    {fileName(item.label, readings)}
                    <span className="viewer__tab-size">{readableSize(item.size)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}

          {error && <p className="notice notice--gap">{error}</p>}
          {busy && !source && <p className="readout__empty">Opening…</p>}

          {selected && (
            <article className="page-card">
              <button
                type="button"
                className="page-card__thumb"
                onClick={() => setShowPage(true)}
                disabled={!source}
                aria-label="Open the page full size"
              >
                {source && !isPdf ? (
                  <img src={source} alt="" />
                ) : (
                  <span className="page-card__pdf" aria-hidden="true">
                    PDF
                  </span>
                )}
                <span className="page-card__zoom">Open</span>
              </button>

              <div className="page-card__body">
                <p className="page-card__kind">{documentTypeLabel(kind)}</p>
                {reading?.attached_for === OTHER_DOCUMENT && (
                  <p className="page-card__added">{addedByStudent(reading.student_label)}</p>
                )}
                <p className="page-card__name">
                  {printedName || <span className="page-card__missing">No name on the page</span>}
                  {nameCheck === true && (
                    <span className="page-card__match page-card__match--same">Same name as the nomination</span>
                  )}
                  {nameCheck === false && (
                    <span className="page-card__match page-card__match--differs">
                      Not the name on the nomination
                    </span>
                  )}
                </p>
                {facts.length > 0 || dates.length > 0 ? (
                  <dl className="page-card__facts">
                    {facts.map(([label, value]) => (
                      <div key={label}>
                        <dt>{label}</dt>
                        <dd>{value}</dd>
                      </div>
                    ))}
                    {dates.length > 0 && (
                      <div>
                        <dt>{dates.length === 2 ? "Dates" : "Date"}</dt>
                        <dd>{dates.join(" to ")}</dd>
                      </div>
                    )}
                  </dl>
                ) : (
                  <p className="page-card__missing">
                    Nothing could be read from this page. Open it and read it.
                  </p>
                )}
              </div>
            </article>
          )}

          {selected && (
            <div className="viewer__open">
              <button className="button" type="button" onClick={() => setShowPage(true)} disabled={!source}>
                Open the page
              </button>
              {detailCount > 0 && (
                <button className="button button--quiet" type="button" onClick={() => setShowDetails(true)}>
                  All details ({detailCount})
                </button>
              )}
              {onWhatWasRead && (
                <button
                  className="button button--quiet"
                  type="button"
                  onClick={onWhatWasRead}
                  aria-haspopup="dialog"
                >
                  What was read
                </button>
              )}
            </div>
          )}

          {selected && (
            <Overlay
              open={showDetails}
              onClose={() => setShowDetails(false)}
              title={documentTypeLabel(kind)}
              subtitle="Everything read from this page. Check anything that matters against the page itself."
              size="md"
            >
              <AllDetails fields={fields} dossier={dossier} visuals={visuals} />
            </Overlay>
          )}

          {selected && source && (
            <Overlay
              open={showPage}
              onClose={() => setShowPage(false)}
              title={fileName(selected.label, readings)}
              subtitle="Shown exactly as it was uploaded"
              size="xl"
            >
              <PageFrame
                url={source}
                isPdf={isPdf}
                title={fileName(selected.label, readings)}
                busy={busy}
              />
            </Overlay>
          )}
        </>
      )}
    </section>
  );
}
