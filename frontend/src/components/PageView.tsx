/* A page shown full size in a box, and the button that opens one of the
 * student's own.
 *
 * `PageFrame` is the page itself: a PDF in the browser's own viewer, a picture
 * as a picture. The Documents panel shows the pages a nomination holds in it.
 *
 * `ViewPage` is the student's "View" (the author's ask, 7 October 2026): a file
 * uploaded on the Prepare screen is shown back before anything is saved, so the
 * student can check it is the page they meant. A file not saved yet never leaves
 * the browser to be shown; a page a saved draft holds comes from the server with
 * the session header, like any held page.
 *
 * What is drawn is decided by the file's first bytes - the signatures the server
 * accepts an upload by (src/extraction/security.py) - never by its name or by the
 * type a browser guesses from the name. A blob URL carries this portal's own
 * origin, so a web page renamed to .pdf would run as the portal inside the frame.
 * A PDF is therefore handed to the frame typed as a PDF, a picture only ever goes
 * in an <img>, and anything else is not drawn at all.
 */

import { useEffect, useState } from "react";
import { ApiError, fetchEvidence } from "../api/client";
import { Overlay } from "./Overlay";
import "./PageView.css";

const PDF = "application/pdf";

/* The three kinds of file an upload is accepted as, by their leading bytes. */
const SIGNATURES: [string, number[]][] = [
  [PDF, [0x25, 0x50, 0x44, 0x46, 0x2d]], // %PDF-
  ["image/jpeg", [0xff, 0xd8, 0xff]],
  ["image/png", [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]],
];

/** The media type a file's first bytes show, or "" when it is none of the three. */
async function pageType(blob: Blob): Promise<string> {
  const head = new Uint8Array(await blob.slice(0, 8).arrayBuffer());
  const match = SIGNATURES.find(([, bytes]) => bytes.every((byte, at) => head[at] === byte));
  return match ? match[0] : "";
}

/* Where a page comes from: the file still in the student's browser, or a page a
   saved draft already holds on the server. */
export type PageSource = { file: File } | { nominationId: string; documentId: string };

/** One page at full size: a PDF in the browser's own viewer, a picture as a picture. */
export function PageFrame({
  url,
  isPdf,
  title,
  busy = false,
}: {
  url: string;
  isPdf: boolean;
  title: string;
  busy?: boolean;
}) {
  return (
    <figure className={`viewer__frame ${busy ? "viewer__frame--busy" : ""}`}>
      {isPdf ? (
        <iframe title={title} src={`${url}#navpanes=0&view=FitH`} className="viewer__page" />
      ) : (
        <img alt={title} src={url} className="viewer__page viewer__page--img" />
      )}
    </figure>
  );
}

/** A "View" button that opens one of the student's own files in a box. */
export function ViewPage({
  source,
  title,
  className = "button",
}: {
  source: PageSource;
  /* Names the box: the file's own name where the browser still has it. */
  title: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const key =
    "file" in source
      ? `${source.file.name}:${source.file.size}:${source.file.lastModified}`
      : `${source.nominationId}/${source.documentId}`;
  return (
    <>
      <button
        type="button"
        className={className}
        onClick={() => setOpen(true)}
        aria-haspopup="dialog"
      >
        View
      </button>
      <Overlay
        open={open}
        onClose={() => setOpen(false)}
        title={title}
        subtitle="Shown exactly as you uploaded it"
        size="xl"
      >
        <LoadedPage key={key} source={source} title={title} />
      </Overlay>
    </>
  );
}

/* Mounted only while the box is open (see Overlay), so a closed box holds no copy
   of the file and no blob URL; closing it revokes the URL. */
function LoadedPage({ source, title }: { source: PageSource; title: string }) {
  const file = "file" in source ? source.file : null;
  const nominationId = "file" in source ? "" : source.nominationId;
  const documentId = "file" in source ? "" : source.documentId;
  const [page, setPage] = useState<{ url: string; isPdf: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let url = "";
    const load = async () => {
      try {
        const blob = file ?? (await fetchEvidence(nominationId, documentId, controller.signal));
        const type = await pageType(blob);
        if (controller.signal.aborted) return;
        if (!type) {
          setError("This file cannot be shown here.");
          return;
        }
        url = URL.createObjectURL(new Blob([blob], { type }));
        setPage({ url, isPdf: type === PDF });
      } catch (cause) {
        if (controller.signal.aborted) return;
        setError(cause instanceof ApiError ? cause.message : "This file could not be opened.");
      }
    };
    void load();
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [file, nominationId, documentId]);

  if (error) return <p className="notice notice--gap">{error}</p>;
  if (!page) return <p className="readout__empty">Opening…</p>;
  return <PageFrame url={page.url} isPdf={page.isPdf} title={title} />;
}
