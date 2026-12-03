/* An open nomination, over the list it was opened from (3 December 2026): a tall
 * column in the middle of the screen, and a card on either side of it that a row
 * of the column opens.
 *
 * The list stays where it was, dimmed behind, so closing the column puts the
 * reviewer back on the row they left. Both sides stay clear until a reviewer asks
 * for something - "right and left will be blank" - and a card then slides out
 * from behind the column towards its own side, so the row and what it opened read
 * as one thing. Each side holds one card at a time; on a wide screen both can be
 * open together, so a stated figure on the left sits beside the page it came from
 * on the right. A narrower screen holds one card and moves the column aside for
 * it; a phone opens the column as the whole screen and each card as a sheet from
 * the bottom, the way every other box here does.
 *
 * The whole of it is the browser's own modal <dialog>, so the list behind is out
 * of reach of the keyboard and of a screen reader while it is open, and it sits
 * above everything on the page. A card inside it is not a dialog of its own: the
 * column beside it stays usable, because comparing the two is the point. It still
 * behaves like one where it matters - focus moves into it, Escape and the
 * browser's Back close it, and focus returns to the row that opened it.
 */

import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useBackStep } from "../backSteps";
import { Overlay } from "../components/Overlay";
import { useLatest } from "../usePoll";
import type { Side, Travel } from "./deskKit";
import "./Desk.css";

/* What one card shows. `key` names the card, so a different card on the same
   side replaces the body rather than leaving the last one's state behind. */
export interface CardSpec {
  key: string;
  title: ReactNode;
  subtitle?: ReactNode;
  body: ReactNode;
}

/* The longest a closing card, or the closing desk, is kept for its way out
   before it goes anyway: an animation that never ends (a hidden tab) must not
   keep either on the screen. */
const LEAVE_MS = 320;

/* The parts of the desk that are nothing but the dimmed list behind it carry
   data-desk-outside, so a press there is a press outside the column and its
   cards. */
function isOutside(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && target.dataset.deskOutside !== undefined;
}

export function DeskDialog({
  label,
  leaving,
  left,
  right,
  inline,
  travel,
  onCloseCard,
  onCloseCards,
  onDismiss,
  onLeft,
  children,
}: {
  /* What the dialog is called to a screen reader: whose nomination, and for what. */
  label: string;
  /* Closing: the desk plays its way out, then onLeft takes it off the page. */
  leaving: boolean;
  left: CardSpec | null;
  right: CardSpec | null;
  /* Cards beside the column (a wide screen), or as sheets (a narrow one). */
  inline: boolean;
  travel: Travel;
  onCloseCard: (side: Side) => void;
  onCloseCards: () => void;
  /* Close the whole desk: Escape with no card open, a press outside it. */
  onDismiss: () => void;
  onLeft: () => void;
  /* The column. */
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  /* Where the last press began: a drag that starts on a card and ends outside
     it, selecting text, is not a press outside. */
  const pressedOutside = useRef(false);
  const cardOpen = left !== null || right !== null;
  const whenLeft = useLatest(onLeft);

  /* Modal from the moment it is on the page, and closed before it leaves it, so
     the browser puts focus back on the row in the list that opened it. */
  useLayoutEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (!element.open) element.showModal();
    element.querySelector<HTMLElement>(".desk-summary")?.focus({ preventScroll: true });
    return () => {
      if (element.open) element.close();
    };
  }, []);

  useEffect(() => {
    if (!leaving) return;
    const timer = window.setTimeout(() => whenLeft.current(), LEAVE_MS);
    return () => window.clearTimeout(timer);
  }, [leaving, whenLeft]);

  return (
    <dialog
      ref={dialog}
      className="desk-dialog"
      aria-label={label}
      data-state={leaving ? "leaving" : "open"}
      data-desk-outside=""
      onCancel={(event) => {
        /* Escape: an open card goes first, then the desk. The parent owns what is
           open, so it is asked rather than the dialog closing itself. */
        event.preventDefault();
        if (cardOpen) onCloseCards();
        else onDismiss();
      }}
      onClose={(event) => {
        /* Closed by the browser without asking - a second Escape in a row may not
           be refused - so the parent is told and the two never disagree. The
           event comes a moment after the closing, so a dialog opened again since
           (React's development double run of the effect above) stays open. */
        if (!leaving && !event.currentTarget.open) onDismiss();
      }}
      onPointerDown={(event) => {
        pressedOutside.current = isOutside(event.target);
      }}
      onClick={(event) => {
        if (!pressedOutside.current || !isOutside(event.target)) return;
        pressedOutside.current = false;
        if (cardOpen) onCloseCards();
        else onDismiss();
      }}
      onAnimationEnd={(event) => {
        if (leaving && (event.target as Element).classList.contains("desk-summary")) onLeft();
      }}
    >
      <div
        className="desk"
        data-left={left ? "open" : undefined}
        data-right={right ? "open" : undefined}
        data-travel={travel}
        data-desk-outside=""
      >
        <div className="desk__side desk__side--left" data-desk-outside="">
          <DeskCard side="left" card={left} inline={inline} onClose={() => onCloseCard("left")} />
        </div>
        {children}
        <div className="desk__side desk__side--right" data-desk-outside="">
          <DeskCard side="right" card={right} inline={inline} onClose={() => onCloseCard("right")} />
        </div>
      </div>
    </dialog>
  );
}

function DeskCard({
  side,
  card,
  inline,
  onClose,
}: {
  side: Side;
  card: CardSpec | null;
  inline: boolean;
  onClose: () => void;
}) {
  const titleId = useId();
  const panel = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  /* The row that opened the card, to give focus back to when it closes. */
  const opener = useRef<HTMLElement | null>(null);

  /* The card on its way out is the last one shown, kept until its exit has run:
     state that follows a prop, adjusted while rendering as React recommends. */
  const [held, setHeld] = useState<CardSpec | null>(card);
  const [leaving, setLeaving] = useState(false);
  if (card && (held?.key !== card.key || leaving)) {
    setHeld(card);
    setLeaving(false);
  }
  if (!card && held && !leaving) {
    setLeaving(true);
  }
  const shown = card ?? held;
  const key = card?.key ?? null;

  /* The browser's Back closes the card, as its Close button does. A sheet on a
     narrow screen is an Overlay, which takes care of that itself. */
  useBackStep(inline && card !== null, onClose);

  useEffect(() => {
    if (!leaving) return;
    const timer = window.setTimeout(() => {
      setHeld(null);
      setLeaving(false);
    }, LEAVE_MS);
    return () => window.clearTimeout(timer);
  }, [leaving]);

  /* Into the card when it opens or changes, remembering the row pressed. */
  useEffect(() => {
    if (!inline || key === null) return;
    const active = document.activeElement;
    if (active instanceof HTMLElement && !panel.current?.contains(active)) opener.current = active;
    heading.current?.focus({ preventScroll: true });
  }, [inline, key]);

  /* Back to that row when it closes, unless the reader has already moved on. */
  const isOpen = card !== null;
  useEffect(() => {
    if (!inline || isOpen) return;
    const back = opener.current;
    opener.current = null;
    const active = document.activeElement;
    const lost = active === null || active === document.body || Boolean(panel.current?.contains(active));
    if (back && back.isConnected && lost) back.focus({ preventScroll: true });
  }, [inline, isOpen]);

  if (!inline) {
    return (
      <Overlay
        open={card !== null}
        onClose={onClose}
        title={shown?.title ?? ""}
        subtitle={shown?.subtitle}
        size="md"
      >
        {card?.body}
      </Overlay>
    );
  }

  if (!shown) return null;

  return (
    <aside
      ref={panel}
      id={`desk-card-${side}`}
      className={`desk-card desk-card--${side}`}
      data-state={leaving ? "leaving" : "open"}
      aria-labelledby={titleId}
      onKeyDown={(event) => {
        /* Escape in the card closes the card, not the desk around it - and not a
           box opened from the card, which closes itself. */
        if (event.key !== "Escape") return;
        const target = event.target as Element;
        if (target.closest("dialog") !== event.currentTarget.closest("dialog")) return;
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }}
      onAnimationEnd={(event) => {
        if (event.target === event.currentTarget && leaving) {
          setHeld(null);
          setLeaving(false);
        }
      }}
    >
      <header className="desk-card__head">
        <div className="desk-card__titles">
          <h2 className="desk-card__title" id={titleId} ref={heading} tabIndex={-1}>
            {shown.title}
          </h2>
          {shown.subtitle && <p className="desk-card__subtitle">{shown.subtitle}</p>}
        </div>
        <button className="desk-card__close" type="button" onClick={onClose} aria-label="Close">
          <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
            <path d="M5 5l10 10M15 5L5 15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          </svg>
        </button>
      </header>
      <div className="desk-card__body" key={shown.key}>
        {shown.body}
      </div>
    </aside>
  );
}
