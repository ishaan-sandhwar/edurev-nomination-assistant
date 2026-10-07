/* What was read out of the files a student uploaded, one card per file.
 *
 * Files are uploaded on the checklist rows themselves. The one file this panel
 * takes is a payment receipt, on the card of the certificate it paid for. It used
 * to be a drop zone for one merged PDF of the whole packet, which is work no
 * student should have to do when every row can take its own file.
 *
 * Two things it is careful to say plainly. The route each file took is shown,
 * because it is the honest answer to "where did my certificate go": a PDF with a
 * text layer and a scan that local OCR could read never leave the machine (design
 * rules §6). And a failed read is reported as "this one needs a person", never as
 * a problem with the document (design rules §2, rule 2).
 */

import { useState } from "react";
import { Overlay } from "../components/Overlay";
import { Provenance } from "../components/Provenance";
import { DocumentIntelligence } from "../components/DocumentIntelligence";
import { DocumentAlerts } from "../components/DocumentAlerts";
import { VerifyDocument } from "../components/VerifyDocument";
import { ViewPage, type PageSource } from "../components/PageView";
import { waitsForCheck } from "../components/verifyKit";
import { RAISED } from "../components/alertKit";
import type {
  DocumentVerification,
  ExtractedField,
  ExtractionResult,
  NotCheckedEntry,
  ResearchFinding,
} from "../api/types";
import { ROUTE_LABELS, documentTypeLabel, fieldLabel, fieldValue } from "../plain";

interface EvidenceProps {
  results: ExtractionResult[];
  /* Checklist row labels by code, so each card says which row its file was
     uploaded on - what is in which document, in the student's words. */
  labels: Record<string, string>;
  /* The category currently on the form, so a suggestion already chosen reads as
     chosen rather than offering itself again. */
  currentCategory: string;
  /* The research finding travels with the choice, so choosing its best fit also
     brings the route, level and course that go with it. */
  onCategoryChosen: (category: string, research: ResearchFinding | null) => void;
  onCleared: () => void;
  /* Sends a file again with a badge or share link the student gave for it. */
  onLink?: (documentId: string, url: string) => Promise<void>;
  /* Why a document the issuer's site could check was not checked, by document id. */
  notChecked?: Record<string, NotCheckedEntry>;
  onReason?: (documentId: string, entry: NotCheckedEntry | null) => void;
  /* Reads a payment receipt uploaded on a certificate's card and sets that
     certificate's fee from it. */
  onReceipt?: (certificateId: string, file: File) => Promise<void>;
  /* Where each file can be shown back from, by document id. */
  pageOf?: (documentId: string) => PageSource | null;
}

/* The receipt for one certificate's fee, uploaded on that certificate's card, so
   which certificate it paid for is never a guess (src/research/receipt.py). There
   is no checklist row for it: no published list asks for a receipt. */
function ReceiptUpload({ onFile }: { onFile: (file: File) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="readout__receipt">
      <p>Paid a fee for this exam or course? The amount on your receipt becomes its fee.</p>
      <label className="doc__attach" data-busy={busy}>
        <input
          type="file"
          accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
          disabled={busy}
          onChange={async (event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (!file) return;
            setBusy(true);
            try {
              await onFile(file);
            } finally {
              setBusy(false);
            }
          }}
        />
        <span>{busy ? "Reading…" : "Upload the receipt"}</span>
      </label>
    </div>
  );
}

/* The fields a student checks first, in this order. A file can carry thirty -
   an exam form prints the parents' names, the exam cities and the fee - and all
   of them are one click away, but the card shows what the claim rests on. */
const KEY_FIELDS = [
  "document_type",
  "role",
  "holder_name",
  "issuing_authority",
  "organization",
  "verification_id",
  "start_date",
  "end_date",
  "duration_months",
  "stipend_amount_inr",
];
const SHOWN_ON_CARD = 5;

function onCard(fields: ExtractedField[]): ExtractedField[] {
  const ranked = KEY_FIELDS.map((name) => fields.find((field) => field.name === name)).filter(
    (field): field is ExtractedField => Boolean(field),
  );
  const chosen = ranked.slice(0, SHOWN_ON_CARD);
  // Anything the reader was unsure of is always in view, whatever its rank.
  for (const field of fields) {
    if (field.needs_review && !chosen.includes(field)) chosen.push(field);
  }
  return chosen;
}

/* "From" and "To" read as a span. A certificate prints one date - when the course
   was completed or the certificate issued - and "To" alone beside it reads as half
   of something missing. */
function labelFor(name: string, all: ExtractedField[]): string {
  const hasStart = all.some((field) => field.name === "start_date" && field.value);
  if (name === "end_date" && !hasStart) return "Completed on";
  return fieldLabel(name);
}

/* Where the check on the issuer's site stands, on the card itself, with the button
   to do it. It used to live only inside "All details", which students did not open
   (6 October 2026). */
function CheckRow({
  verification,
  entry,
  onVerify,
}: {
  verification: DocumentVerification;
  entry?: NotCheckedEntry;
  onVerify?: () => void;
}) {
  if (verification.accepts_link) {
    return (
      <div className="readout__check readout__check--waiting">
        <span className="readout__check-text">
          {entry
            ? "📝 Not checked on the issuer's site - you gave a reason"
            : "⏳ Not checked on the issuer's site yet"}
        </span>
        {onVerify && (
          <button
            className={`button ${entry ? "" : "button--primary"}`}
            type="button"
            onClick={onVerify}
          >
            Verify
          </button>
        )}
      </div>
    );
  }
  if (verification.capture) {
    return (
      <div className="readout__check">
        <span className="readout__check-text">✅ Opened on the issuer&rsquo;s site</span>
      </div>
    );
  }
  if (verification.outcome === "confirmed") {
    return (
      <div className="readout__check">
        <span className="readout__check-text">✅ {verification.badge}</span>
      </div>
    );
  }
  return null;
}

/* The file a card was read from, shown back in a box: by its own name while the
   browser still has it, by what it reads as once only the server does. */
function ViewFile({
  source,
  result,
}: {
  source: PageSource | null | undefined;
  result: ExtractionResult;
}) {
  if (!source) return null;
  const title = "file" in source ? source.file.name : documentTypeLabel(result.document_type);
  return <ViewPage source={source} title={title} />;
}

function FieldList({ fields, all = fields }: { fields: ExtractedField[]; all?: ExtractedField[] }) {
  /* When every value needs checking - a page held back as a whole - it is said
     once above the list, not under each row. */
  const everyRow = fields.length > 1 && fields.every((field) => field.needs_review);
  return (
    <>
      {everyRow && <p className="readout__conf">Check every value below against the page.</p>}
      <dl className="readout__fields">
        {fields.map((field) => (
          <div
            key={field.name}
            className={`readout__row ${field.needs_review && !everyRow ? "readout__row--check" : ""}`}
          >
            <dt>{labelFor(field.name, all)}</dt>
            <dd>
              {fieldValue(field.name, field.value)}
              {field.needs_review && !everyRow && (
                <span className="readout__conf">unclear - check this</span>
              )}
            </dd>
          </div>
        ))}
      </dl>
    </>
  );
}

export function Evidence({
  results,
  labels,
  currentCategory,
  onCategoryChosen,
  onCleared,
  onLink,
  onReceipt,
  notChecked,
  onReason,
  pageOf,
}: EvidenceProps) {
  const [detailsOf, setDetailsOf] = useState<string | null>(null);
  const [verifying, setVerifying] = useState<string | null>(null);
  const [rechecking, setRechecking] = useState<string | null>(null);

  /* Verify runs every automatic check again first - the QR code, the ID with the
     issuer, the issuer's page - and only what that still cannot check asks the
     student for a badge link or a reason. */
  function verify(documentId: string): void {
    if (!onLink) return;
    setVerifying(documentId);
    setRechecking(documentId);
    onLink(documentId, "")
      .catch(() => {
        /* The box says what is still missing; nothing to show here. */
      })
      .finally(() => setRechecking((current) => (current === documentId ? null : current)));
  }

  if (results.length === 0) return null;
  const detailed = results.find(
    (result) => (result.document_id || result.source_label) === detailsOf,
  );
  const checking = verifying
    ? results.find((result) => result.document_id === verifying)
    : undefined;

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">What was read from your files</h2>
        <button className="button button--quiet" type="button" onClick={onCleared}>
          Clear
        </button>
      </header>

      {results.map((result) => (
        <article key={result.document_id || result.source_label} className="readout">
          <header className="readout__head">
            <span className="readout__name">
              {result.attached_for && labels[result.attached_for] && (
                <b className="readout__for">
                  {labels[result.attached_for]}
                  {result.student_label ? `: ${result.student_label}` : ""}
                </b>
              )}
              {documentTypeLabel(result.document_type)}
            </span>
            <span className="readout__tools">
              {/* The file itself, beside what was read from it: the student checks
                  it is the page they meant (the author's ask, 7 October 2026). */}
              <ViewFile
                source={result.document_id ? pageOf?.(result.document_id) : null}
                result={result}
              />
              <span
                className={`chip ${result.usable ? "chip--met" : "chip--unknown"}`}
                title={result.note}
              >
                {ROUTE_LABELS[result.route] ?? result.route}
              </span>
            </span>
          </header>

          {/* Found on the file itself - an AI tool's label, a blank picture - and
              said before the values read from it, which it may call into question. */}
          <DocumentAlerts readings={[result]} showPage={false} />
          {result.flags
            .filter((flag) => !RAISED[flag.code])
            .map((flag) => (
              <p key={flag.code} className="notice notice--unknown">
                {flag.message}
              </p>
            ))}

          {result.fields.length > 0 ? (
            <>
              <FieldList fields={onCard(result.fields)} all={result.fields} />
              <button
                className="linkish readout__more"
                type="button"
                onClick={() => setDetailsOf(result.document_id || result.source_label)}
              >
                {result.suggested_categories || result.verification
                  ? `All ${result.fields.length} details and how it was checked`
                  : `All ${result.fields.length} details`}
              </button>
            </>
          ) : (
            <p className="readout__empty">
              Nothing could be read from this file automatically. It still counts as
              supplied — a person will read it.
            </p>
          )}

          {result.verification && (
            <CheckRow
              verification={result.verification}
              entry={notChecked?.[result.document_id]}
              onVerify={
                onLink && waitsForCheck(result) ? () => verify(result.document_id) : undefined
              }
            />
          )}

          {onReceipt && result.research?.needs_fee && (
            <ReceiptUpload onFile={(file) => onReceipt(result.document_id, file)} />
          )}

        </article>
      ))}

      {checking && onLink && (
        <VerifyDocument
          key={checking.document_id}
          reading={checking}
          checking={rechecking === checking.document_id}
          label={checking.attached_for ? labels[checking.attached_for] : undefined}
          entry={notChecked?.[checking.document_id]}
          onLink={(url) => onLink(checking.document_id, url)}
          onReason={(entry) => onReason?.(checking.document_id, entry)}
          onClose={() => setVerifying(null)}
        />
      )}

      <Overlay
        open={Boolean(detailed)}
        onClose={() => setDetailsOf(null)}
        title={detailed ? documentTypeLabel(detailed.document_type) : ""}
        subtitle={
          detailed?.attached_for && labels[detailed.attached_for]
            ? `Uploaded for: ${labels[detailed.attached_for]}`
            : "Everything read from this file"
        }
        size="xl"
      >
        {detailed && (
          <div className="readout-box">
            <div className="readout-box__fields">
              <FieldList fields={detailed.fields} />
            </div>
            <div className="readout-box__side">
              {detailed.suggested_categories && (
                <DocumentIntelligence
                  research={detailed.research}
                  ranking={detailed.suggested_categories}
                  current={currentCategory}
                  onChoose={(category, research) => {
                    onCategoryChosen(category, research);
                    setDetailsOf(null);
                  }}
                />
              )}
              {detailed.verification && <Provenance verification={detailed.verification} />}
            </div>
          </div>
        )}
      </Overlay>
    </section>
  );
}
