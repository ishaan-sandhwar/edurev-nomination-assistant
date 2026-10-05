/* A small "i" that opens the explanation a panel used to print under itself.
 *
 * The why behind a figure - where a record came from, what a chart counts - is
 * worth having and not worth reading every time. One click shows it in a box in
 * the middle of the screen; the panel keeps only what the reviewer acts on.
 */

import { useState, type ReactNode } from "react";
import { Overlay } from "./Overlay";
import "./InfoButton.css";

export function InfoButton({
  title,
  text,
  children,
  label = "What this means",
}: {
  title: string;
  /* Plain text, one paragraph per line break. */
  text?: string | null;
  children?: ReactNode;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  if (!text && !children) return null;
  return (
    <>
      <button
        type="button"
        className="info-button"
        onClick={() => setOpen(true)}
        aria-label={label}
        title={label}
      >
        <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
          <circle cx="10" cy="10" r="7.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
          <path d="M10 9v5M10 6.2v.1" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
        </svg>
      </button>
      <Overlay open={open} onClose={() => setOpen(false)} title={title} size="sm">
        {text
          ?.split(/\n+/)
          .filter(Boolean)
          .map((paragraph) => (
            <p className="info-button__text" key={paragraph.slice(0, 40)}>
              {paragraph}
            </p>
          ))}
        {children}
      </Overlay>
    </>
  );
}
