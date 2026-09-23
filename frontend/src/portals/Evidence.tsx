/* What was read out of the files a student uploaded, one card per file.
 *
 * Files are uploaded on the checklist rows themselves; this panel no longer takes
 * any. It used to be a drop zone for one merged PDF of the whole packet, which is
 * work no student should have to do when every row can take its own file.
 *
 * Two things it is careful to say plainly. The route each file took is shown,
 * because it is the honest answer to "where did my certificate go": a PDF with a
 * text layer and a scan that local OCR could read never leave the machine (design
 * rules §6). And a failed read is reported as "this one needs a person", never as
 * a problem with the document (design rules §2, rule 2).
 */

import { Provenance } from "../components/Provenance";
import { DocumentIntelligence } from "../components/DocumentIntelligence";
import type { ExtractionResult, ResearchFinding } from "../api/types";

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
}

export function Evidence({
  results,
  labels,
  currentCategory,
  onCategoryChosen,
  onCleared,
  onLink,
}: EvidenceProps) {
  if (results.length === 0) return null;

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
                <b className="readout__for">{labels[result.attached_for]}</b>
              )}
              {result.source_label}
            </span>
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
            <DocumentIntelligence
              research={result.research}
              ranking={result.suggested_categories}
              current={currentCategory}
              onChoose={onCategoryChosen}
            />
          )}

          {result.verification && (
            <Provenance
              verification={result.verification}
              onLink={onLink ? (url) => onLink(result.document_id, url) : undefined}
            />
          )}
        </article>
      ))}
    </section>
  );
}
