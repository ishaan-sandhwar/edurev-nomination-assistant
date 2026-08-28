/* The pages of a nomination, opened in place.
 *
 * This is the panel the whole committee-workload argument rests on. Today a
 * reviewer downloads one merged PDF, opens it in another application, scrolls to
 * find the certificate, and switches back to whatever they were checking it
 * against. Here the page is beside the checks, and switching between five
 * documents is five clicks rather than five downloads.
 *
 * Two implementation notes that are not incidental.
 *
 * **A blob URL, not a direct src.** The route needs the session header and an
 * <iframe src="..."> sends none, so the page is fetched like any other request
 * and handed to the browser as a blob. That also keeps the bytes out of the
 * address bar and out of browser history. Every URL created here is revoked when
 * the viewer moves on or unmounts; leaking them would hold whole certificates in
 * memory for as long as the tab lived.
 *
 * **Nothing here judges the page.** The viewer shows what was uploaded. Whether
 * an issuing authority confirms it is the provenance panel's question, and
 * whether it satisfies a criterion is the reviewer's (design rules §2, rule 2).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, listEvidence, openEvidence } from "../api/client";
import type { EvidenceDocument } from "../api/types";
import "./EvidenceViewer.css";

function readableSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

interface EvidenceViewerProps {
  nominationId: string;
}

export function EvidenceViewer({ nominationId }: EvidenceViewerProps) {
  const [documents, setDocuments] = useState<EvidenceDocument[]>([]);
  const [note, setNote] = useState("");
  const [selected, setSelected] = useState<EvidenceDocument | null>(null);
  const [source, setSource] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /* The blob URL currently handed to the browser. Kept in a ref rather than
     state so the cleanup below revokes the right one even if a second document
     was opened before the first finished loading. */
  const objectUrl = useRef<string | null>(null);

  const release = useCallback(() => {
    if (objectUrl.current) {
      URL.revokeObjectURL(objectUrl.current);
      objectUrl.current = null;
    }
  }, []);

  /* No state is reset here when the nomination changes, because the nomination
     is this component's key at the mount site: React unmounts and remounts it,
     which starts every field fresh and runs the cleanup below on the way out.
     Resetting inside the effect would do the same work one render later, and
     would leave a stale page on screen for that render. */
  useEffect(() => {
    const controller = new AbortController();

    listEvidence(nominationId, controller.signal)
      .then((body) => {
        setDocuments(body.documents);
        setNote(body.note);
        setError(null);
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setError(cause instanceof ApiError ? cause.message : "The pages could not be listed.");
      });

    return () => {
      controller.abort();
      release();
    };
  }, [nominationId, release]);

  async function show(document: EvidenceDocument): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const url = await openEvidence(nominationId, document.document_id);
      release();
      objectUrl.current = url;
      setSource(url);
      setSelected(document);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That page could not be opened.");
    } finally {
      setBusy(false);
    }
  }

  if (error && documents.length === 0) {
    return (
      <section className="panel">
        <h2 className="panel__title">Pages</h2>
        <p className="notice notice--gap">{error}</p>
      </section>
    );
  }

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Pages</h2>
        {documents.length > 0 && (
          <span className="fineprint">{documents.length} held</span>
        )}
      </header>

      {documents.length === 0 ? (
        <p className="readout__empty">{note || "No pages are held for this nomination."}</p>
      ) : (
        <>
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
                  <span className="viewer__tab-label">{item.label}</span>
                  <span className="viewer__tab-size">{readableSize(item.size)}</span>
                </button>
              </li>
            ))}
          </ul>

          {error && <p className="notice notice--gap">{error}</p>}

          {!selected && !busy && (
            <p className="readout__empty">
              Choose a page to read it here. Nothing needs downloading.
            </p>
          )}

          {busy && <p className="readout__empty">Opening…</p>}

          {selected && source && !busy && (
            <figure className="viewer__frame">
              {selected.media_type === "application/pdf" ? (
                <iframe title={selected.label} src={source} className="viewer__page" />
              ) : (
                <img alt={selected.label} src={source} className="viewer__page viewer__page--img" />
              )}
              <figcaption className="viewer__caption">
                {selected.label} — shown as uploaded. Nothing on this page has been
                altered, and nothing here judges it.
              </figcaption>
            </figure>
          )}
        </>
      )}
    </section>
  );
}
