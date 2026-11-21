/* A box that opens over the page: a centred dialog, or a drawer from the side.
 *
 * Built on the browser's own <dialog>, opened with showModal(), so the page
 * behind it is inert, Escape closes it and focus comes back to whatever opened it
 * without any of that being hand-written here. A click on the dimmed backdrop
 * closes it too: the backdrop belongs to the dialog element, and the panel inside
 * fills the element, so a click whose target is the element itself was outside
 * the panel.
 *
 * What is inside mounts only while it is open. A drawer holding a document viewer
 * should cost nothing on a screen where nobody opens it.
 */

import { useEffect, useId, useRef, type ReactNode } from "react";
import { useBackStep } from "../backSteps";
import "./Overlay.css";

export function Overlay({
  open,
  onClose,
  title,
  subtitle,
  kind = "modal",
  size = "md",
  footer,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  subtitle?: ReactNode;
  /* "modal" sits in the middle of the screen; "drawer" slides in from the right,
     and on a phone both rise from the bottom. */
  kind?: "modal" | "drawer";
  size?: "sm" | "md" | "lg" | "xl";
  /* The actions, kept in view below a body that scrolls. */
  footer?: ReactNode;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  // The browser's Back closes a popup, as Close and Escape do. On a phone the back
  // gesture is the usual way out of one.
  useBackStep(open, onClose);

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) element.showModal();
    if (!open && element.open) element.close();
  }, [open]);

  return (
    <dialog
      ref={dialog}
      className={`overlay overlay--${kind} overlay--${size}`}
      aria-labelledby={titleId}
      onCancel={(event) => {
        // Escape. The dialog would close itself; the parent owns `open`, so it
        // is asked instead and the two never disagree.
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      {open && (
        <div className="overlay__panel">
          <header className="overlay__head">
            <div className="overlay__titles">
              <h2 className="overlay__title" id={titleId}>
                {title}
              </h2>
              {subtitle && <p className="overlay__subtitle">{subtitle}</p>}
            </div>
            <button className="overlay__close" type="button" onClick={onClose} aria-label="Close">
              <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
                <path d="M5 5l10 10M15 5L5 15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              </svg>
            </button>
          </header>
          <div className="overlay__body">{children}</div>
          {footer && <footer className="overlay__foot">{footer}</footer>}
        </div>
      )}
    </dialog>
  );
}
