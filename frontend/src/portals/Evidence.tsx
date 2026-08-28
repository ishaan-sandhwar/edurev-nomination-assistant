/* Attaching evidence, and showing what was read out of it.
 *
 * Two things this panel is careful to say plainly.
 *
 * The route each file took is shown, because it is the honest answer to "where
 * did my certificate go". A PDF with a text layer and a scan that local OCR could
 * read never leave the machine; only a scan neither could read reaches a model.
 * Most files never do (design rules §6), and a student is entitled to see which
 * theirs was rather than be told to trust it.
 *
 * A failed read is reported as "this one needs a person", never as a problem with
 * the document. Nothing here judges whether a document is genuine — it reports
 * what is printed and how clearly it could be read (design rules §2, rule 2).
 */

import { useRef, useState } from "react";
import { ApiError, extractDocument } from "../api/client";
import { Provenance } from "../components/Provenance";
import { Suggestions } from "../components/Suggestions";
import type { DocumentRequirement, ExtractionResult } from "../api/types";

const ROUTE_LABELS: Record<string, string> = {
  cache: "already read once — free",
  registry: "known certificate layout — read here, free",
  text_layer: "PDF text layer — read here, free",
  ocr: "scanned, read here by OCR — free",
  vision_model: "scan sent to a vision model",
  failed: "could not be read",
};

interface EvidenceProps {
  results: ExtractionResult[];
  /* The category currently on the form, so a suggestion already chosen reads as
     chosen rather than offering itself again. */
  currentCategory: string;
  onCategoryChosen: (category: string) => void;
  /* The upload requirements still outstanding. Named rather than counted, so a
     packet whose only remaining file is the nomination form says that. */
  needed: DocumentRequirement[];
  /* The file is handed back with what was read out of it. The caller holds it
     until the draft is saved, because only then is there a nomination id to
     attach it to - and a reviewer with no pages to open is the failure this
     panel exists to prevent. */
  onExtracted: (result: ExtractionResult, file: File) => void;
  onCleared: () => void;
}

export function Evidence({
  results,
  needed,
  currentCategory,
  onCategoryChosen,
  onExtracted,
  onCleared,
}: EvidenceProps) {
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  async function take(files: FileList | null): Promise<void> {
    if (!files || files.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      for (const file of Array.from(files)) {
        onExtracted(await extractDocument(file), file);
      }
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That file could not be read.");
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Evidence</h2>
        {results.length > 0 && (
          <button className="button button--quiet" type="button" onClick={onCleared}>
            Clear
          </button>
        )}
      </header>

      {needed.length === 0 ? (
        <p className="notice notice--met">
          Nothing left to attach. Everything this claim needs is either already
          supplied or is read from your academic record.
        </p>
      ) : (
        <>
          <p className="fineprint">Still to attach:</p>
          {/* The document's name, and a short tag where the University has not
              published it as a requirement. The reasoning behind that tag used to
              be spelled out in full on every row and pushed the list itself off
              the screen; the criteria the University issues are the place for it,
              and a student reading this already has that document. */}
          <ul className="reqlist">
            {needed.map((item) => (
              <li key={item.code}>
                <span className="reqlist__label">{item.label}</span>
                {!item.is_authoritative && (
                  <span className="reqlist__tag">not a published requirement</span>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      {/* Dropping files works as well as choosing them. It stays a <label> around
          a real file input rather than becoming a div with handlers: that is what
          keeps it reachable by keyboard and announced as a file control, and drag
          and drop is added on top rather than in place of it.

          `dragOver` has to call preventDefault on every event, not just the first,
          or the browser keeps its own "no drop here" cursor and then navigates
          away to the dropped file when it is released. */}
      <label
        className="dropzone"
        data-dragging={dragging}
        onDragOver={(event) => {
          event.preventDefault();
          if (!busy) setDragging(true);
        }}
        onDragLeave={(event) => {
          // Fires when the pointer crosses onto a child element too, so the
          // highlight is only dropped when it has actually left the zone.
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
            setDragging(false);
          }
        }}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          if (!busy) void take(event.dataTransfer.files);
        }}
      >
        <input
          ref={input}
          type="file"
          multiple
          accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
          onChange={(event) => take(event.target.files)}
          disabled={busy}
        />
        <span className="dropzone__main">
          {busy
            ? "Reading…"
            : dragging
              ? "Drop them here"
              : "Drag files here, or choose them"}
        </span>
        <span className="dropzone__sub">
          PDF, JPG or PNG. Checked by file signature, not by extension.
        </span>
      </label>

      {error && <p className="notice notice--gap">{error}</p>}

      {results.map((result) => (
        <article key={result.document_id || result.source_label} className="readout">
          <header className="readout__head">
            <span className="readout__name">{result.source_label}</span>
            <span
              className={`chip ${result.usable ? "chip--met" : "chip--unknown"}`}
              title={result.note}
            >
              {ROUTE_LABELS[result.route] ?? result.route}
            </span>
          </header>

          {result.fields.length > 0 ? (
            <dl className="readout__fields">
              {result.fields.map((field) => (
                <div
                  key={field.name}
                  className={`readout__row ${field.needs_review ? "readout__row--check" : ""}`}
                >
                  <dt>{field.name.replace(/_/g, " ")}</dt>
                  <dd>
                    {field.value}
                    <span className="readout__conf">
                      {Math.round(field.confidence * 100)}%
                      {field.needs_review ? " · confirm this" : ""}
                    </span>
                  </dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="readout__empty">
              Nothing could be read from this file automatically. It still counts as
              supplied — a person will read it.
            </p>
          )}

          {result.flags.map((flag) => (
            <p key={flag.code} className="notice notice--unknown">
              {flag.message}
            </p>
          ))}

          {result.suggested_categories && (
            <Suggestions
              suggested={result.suggested_categories}
              current={currentCategory}
              onChoose={onCategoryChosen}
            />
          )}

          {result.verification && <Provenance verification={result.verification} />}
        </article>
      ))}
    </section>
  );
}
