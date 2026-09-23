/* The issuer's own page, as it looked when this system opened it.
 *
 * A badge saying "Issuer-confirmed" asks a reviewer to take this system's word for
 * what a page said. This puts the page itself in front of them: the holder's name
 * where the issuer printed it, the event, the organiser, and whatever else the
 * issuer shows beside them. The committee's trust stays on the issuer
 * (design rules §2, rule 2), and checking the system takes one look.
 *
 * Two things it is careful about.
 *
 * **Which marks are ours.** The only thing this system draws on the picture is an
 * outline around the holder's name. The caption says so, and it is written on the
 * server, where a test reads it - the browser lays it out and does not phrase it.
 *
 * **Where the picture comes from.** Always a route on this API, fetched with the
 * session header; on a nomination, the server's own copy rather than anything the
 * student's browser carried in the draft. The blob URL is revoked when the picture
 * goes, so a named page does not linger in memory for the life of the tab.
 */

import { useEffect, useState } from "react";
import { ApiError, openCapture } from "../api/client";
import type { IssuerCapture } from "../api/types";
import { safeHref } from "../api/links";
import "./IssuerPage.css";

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

function whenTaken(iso: string): string {
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return iso;
  return moment.toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

interface IssuerPageProps {
  capture: IssuerCapture;
  /* Which uploaded file this page answers for, where a panel shows several. */
  title?: string;
}

export function IssuerPage({ capture, title }: IssuerPageProps) {
  const [source, setSource] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [whole, setWhole] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    let made: string | null = null;
    openCapture(capture.image_url, controller.signal)
      .then((url) => {
        if (controller.signal.aborted) {
          URL.revokeObjectURL(url);
          return;
        }
        made = url;
        setSource(url);
        setError(null);
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setError(cause instanceof ApiError ? cause.message : "The picture could not be loaded.");
      });
    return () => {
      controller.abort();
      if (made) URL.revokeObjectURL(made);
    };
  }, [capture.image_url]);

  const where = hostOf(capture.final_url || capture.url);
  const taken = whenTaken(capture.captured_at);

  return (
    <figure className="shot">
      <header className="shot__head">
        <span className="shot__title">{title ?? `${capture.issuer}'s page`}</span>
        {/* The chip repeats the caption's finding in two words for a reviewer
            scanning a column; the caption beneath is the statement. */}
        <span
          className={`chip ${capture.names_holder || capture.names_student ? "chip--met" : "chip--unknown"}`}
        >
          {capture.names_holder
            ? "Name on the page"
            : capture.names_student
              ? "Stated name on the page"
              : capture.name_sought
                ? "Name not found"
                : "Compare by eye"}
        </span>
      </header>

      {source ? (
        <button
          type="button"
          className={`shot__frame ${whole ? "shot__frame--whole" : ""}`}
          onClick={() => setWhole((open) => !open)}
          aria-expanded={whole}
          title={whole ? "Show less" : "Show the whole page"}
        >
          <img
            className="shot__img"
            src={source}
            alt={`${capture.issuer}'s page for this certificate, as it looked on ${taken}`}
          />
        </button>
      ) : error ? (
        <p className="notice notice--gap">{error}</p>
      ) : (
        <p className="readout__empty">Loading the picture of {where}…</p>
      )}

      <figcaption className="shot__caption">
        <span>{capture.caption}</span>
        <span className="shot__meta">
          <a href={safeHref(capture.url)} target="_blank" rel="noopener noreferrer">
            {where}
          </a>
          <span aria-hidden="true"> · </span>
          <time dateTime={capture.captured_at}>opened {taken}</time>
        </span>
      </figcaption>
    </figure>
  );
}
