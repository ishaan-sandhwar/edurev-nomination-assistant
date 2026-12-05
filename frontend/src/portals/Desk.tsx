/* An open nomination, over the list it was opened from (3 December 2026): a tall
 * column in the middle of the screen, and cards on either side of it that the
 * column's rows open.
 *
 * The list stays where it was, dimmed behind, so closing the column puts the
 * reviewer back on the row they left. Both sides stay clear until a reviewer asks
 * for something - "right and left will be blank" - and a card then slides out
 * from behind the column towards its side, so the row and what it opened read as
 * one thing.
 *
 * A side holds as many cards as it has room for (5 December 2026). A short card
 * leaves room under it, and the next card for that side opens there instead of
 * taking its place; a full side sends the card to the other; with both full, the
 * cards on a side share it and the one used longest ago folds to its title bar.
 * Any card can be picked up by its title bar and put on the other side or higher
 * or lower on its own (deskLayout.ts holds the arithmetic). A medium screen has
 * one side, beside the column moved over for it; a phone opens the column as the
 * whole screen and a card as a sheet from the bottom, the way every other box
 * here does.
 *
 * The whole of it is the browser's own modal <dialog>, so the list behind is out
 * of reach of the keyboard and of a screen reader while it is open, and it sits
 * above everything on the page. A card inside it is not a dialog of its own: the
 * column beside it stays usable, because comparing the two is the point. It still
 * behaves like one where it matters - focus moves into it, Escape and the
 * browser's Back close it, and focus returns to the row that opened it.
 */

import {
  memo,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type Ref,
} from "react";
import { flushSync } from "react-dom";
import { useBackStep } from "../backSteps";
import { Overlay } from "../components/Overlay";
import { useLatest } from "../usePoll";
import { cardId, otherSide, type PanelKey, type Side, type Travel } from "./deskKit";
import {
  ROOM_FOR_ONE,
  WIDEST,
  arrange,
  keysOn,
  moved,
  type Box,
  type Placed,
  type Size,
} from "./deskLayout";
import "./Desk.css";

/* What one card shows. */
export interface CardSpec {
  key: string;
  title: ReactNode;
  subtitle?: ReactNode;
  body: ReactNode;
}

/* A card that is open: which, on which side, in the order the sides stack them. */
export interface OpenCard extends Placed {
  spec: CardSpec;
}

/* The longest a closing card, or the closing desk, is kept for its way out
   before it goes anyway: an animation that never ends (a hidden tab) must not
   keep either on the screen. */
const LEAVE_MS = 320;

/* How far a press on a card's title bar travels before it is a drag. */
const DRAG_AFTER = 5;

/* A side narrower than this takes no card: the side a medium screen has folded
   away beside the column. */
const NARROWEST = 240;

/* A card not measured yet asks for nothing, so it moves no other card in the
   moment before its own height is known. */
const UNMEASURED: Size = { head: 0, full: 0 };

/* The parts of the desk that are nothing but the dimmed list behind it carry
   data-desk-outside, so a press there is a press outside the column and its
   cards. */
function isOutside(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && target.dataset.deskOutside !== undefined;
}

function sameBox(a: Box, b: Box): boolean {
  return (
    Math.abs(a.x - b.x) < 0.5 &&
    Math.abs(a.y - b.y) < 0.5 &&
    Math.abs(a.w - b.w) < 0.5 &&
    Math.abs(a.h - b.h) < 0.5
  );
}

function placeAt(spot: Box): CSSProperties {
  return {
    translate: `${spot.x}px ${spot.y}px`,
    width: `${spot.w}px`,
    height: `${spot.h}px`,
  };
}

/* A card in a reviewer's hand: where the pointer is, where on the card it took
   hold, and where the card would go if let go now. Desk coordinates. */
interface Held {
  key: PanelKey;
  x: number;
  y: number;
  grabX: number;
  grabY: number;
  w: number;
  h: number;
  side: Side;
  index: number;
}

/* A card on the screen: open, or on its way out. */
interface Shown {
  key: PanelKey;
  side: Side;
  leaving: boolean;
}

/* The ways a card can be moved without dragging it: the move button, and the
   arrow keys on it. */
type Nudge = "up" | "down" | "left" | "right" | "across";

const NUDGE_KEYS: Record<string, Nudge> = {
  ArrowUp: "up",
  ArrowDown: "down",
  ArrowLeft: "left",
  ArrowRight: "right",
};

export function DeskDialog({
  label,
  leaving,
  cards,
  inline,
  both,
  travel,
  onCloseCard,
  onCloseCards,
  onArrange,
  onRoom,
  onDismiss,
  onLeft,
  children,
}: {
  /* What the dialog is called to a screen reader: whose nomination, and for what. */
  label: string;
  /* Closing: the desk plays its way out, then onLeft takes it off the page. */
  leaving: boolean;
  /* The open cards, in the order each side stacks them. */
  cards: OpenCard[];
  /* Cards beside the column (from a medium screen up), or as sheets (a phone). */
  inline: boolean;
  /* A side on each hand of the column (a wide screen), not one beside it. */
  both: boolean;
  travel: Travel;
  onCloseCard: (key: PanelKey) => void;
  onCloseCards: () => void;
  /* A card was moved: the whole new order. */
  onArrange: (next: Placed[]) => void;
  /* Whether each side has room under its cards for another. */
  onRoom: (room: Record<Side, boolean>) => void;
  /* Close the whole desk: Escape with no card open, a press outside it. */
  onDismiss: () => void;
  onLeft: () => void;
  /* The column. */
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const desk = useRef<HTMLDivElement>(null);
  const leftSide = useRef<HTMLDivElement>(null);
  const rightSide = useRef<HTMLDivElement>(null);
  /* Where the last press began: a drag that starts on a card and ends outside
     it, selecting text, is not a press outside. */
  const pressedOutside = useRef(false);
  const cardOpen = cards.length > 0;
  const whenLeft = useLatest(onLeft);

  /* The room on each side, how tall each card would like to be, and which cards
     were used most lately - all measured, none of it the parent's business. */
  const [lanes, setLanes] = useState<Record<Side, Box> | null>(null);
  const [sizes, setSizes] = useState<Record<string, Size>>({});
  const [recent, setRecent] = useState<PanelKey[]>([]);
  const [held, setHeld] = useState<Held | null>(null);

  /* Cards on the screen, in the order they first opened, which is also the order
     the keyboard reaches them in. A closed card stays until its way out has run;
     the stack order lives in `cards`, so moving a card never re-creates it (its
     scroll and what it has loaded stay). State that follows a prop, adjusted
     while rendering as React recommends. */
  const [shown, setShown] = useState<Shown[]>([]);
  const byKey = new Map(cards.map((card) => [card.key, card]));
  let nextShown: Shown[] | null = null;
  const opened: PanelKey[] = [];
  shown.forEach((item, index) => {
    const card = byKey.get(item.key);
    const want: Shown = card ? { key: item.key, side: card.side, leaving: false } : { ...item, leaving: true };
    if (want.side !== item.side || want.leaving !== item.leaving) {
      nextShown ??= [...shown];
      nextShown[index] = want;
    }
  });
  for (const card of cards) {
    if (!shown.some((item) => item.key === card.key)) {
      nextShown ??= [...shown];
      nextShown.push({ key: card.key, side: card.side, leaving: false });
      opened.push(card.key);
    }
  }
  if (nextShown) setShown(nextShown);
  if (opened.length > 0) {
    setRecent((prior) => [...prior.filter((key) => !opened.includes(key)), ...opened]);
  }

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

  /* The two sides, measured: they change with the window, and on a medium screen
     while the column moves over. A change measured by the observer is drawn in
     the same frame, so no card is ever seen where it no longer fits. */
  useLayoutEffect(() => {
    if (!inline) return;
    const frame = desk.current;
    const left = leftSide.current;
    const right = rightSide.current;
    if (!frame || !left || !right) return;
    const measure = (now: boolean) => {
      const base = frame.getBoundingClientRect();
      const boxOf = (element: HTMLElement): Box => {
        const rect = element.getBoundingClientRect();
        return { x: rect.left - base.left, y: rect.top - base.top, w: rect.width, h: rect.height };
      };
      const next = { left: boxOf(left), right: boxOf(right) };
      const update = () =>
        setLanes((prior) =>
          prior && sameBox(prior.left, next.left) && sameBox(prior.right, next.right) ? prior : next,
        );
      if (now) flushSync(update);
      else update();
    };
    measure(false);
    const observer = new ResizeObserver(() => measure(true));
    observer.observe(frame);
    observer.observe(left);
    observer.observe(right);
    return () => observer.disconnect();
  }, [inline]);

  const measured = useCallback((key: PanelKey, size: Size, now: boolean) => {
    const update = () =>
      setSizes((prior) => {
        const old = prior[key];
        return old && old.head === size.head && old.full === size.full ? prior : { ...prior, [key]: size };
      });
    if (now) flushSync(update);
    else update();
  }, []);

  /* A card pressed, scrolled in or picked up is the one in use: the last to fold. */
  const touch = useCallback((key: PanelKey) => {
    setRecent((prior) => (prior.at(-1) === key ? prior : [...prior.filter((item) => item !== key), key]));
  }, []);

  /* Cards that have played their way out leave the page. */
  const gone = shown
    .filter((item) => item.leaving)
    .map((item) => item.key)
    .join("\n");
  useEffect(() => {
    if (!gone) return;
    const keys = gone.split("\n");
    const timer = window.setTimeout(
      () => setShown((prior) => prior.filter((item) => !(item.leaving && keys.includes(item.key)))),
      LEAVE_MS,
    );
    return () => window.clearTimeout(timer);
  }, [gone]);

  const finished = useCallback((key: PanelKey) => {
    setShown((prior) => prior.filter((item) => !(item.leaving && item.key === key)));
  }, []);

  /* Where everything goes. A card in hand is shown where it would land, with
     the others making room for it. */
  const placed: Placed[] = cards.map(({ key, side }) => ({ key, side }));
  const sizeOf = (key: PanelKey) => sizes[key] ?? UNMEASURED;
  const rank = (key: PanelKey) => {
    const at = recent.indexOf(key);
    return at < 0 ? Number.MAX_SAFE_INTEGER : at;
  };
  const widest = both ? WIDEST : Number.POSITIVE_INFINITY;
  const order = held ? moved(placed, held.key, held.side, held.index) : placed;
  const layout = inline && lanes ? arrange(order, lanes, sizeOf, rank, widest) : null;

  const roomOn = (side: Side) =>
    !layout || !lanes ? true : lanes[side].w >= NARROWEST && layout.free[side] >= ROOM_FOR_ONE;
  const roomLeft = roomOn("left");
  const roomRight = roomOn("right");
  useEffect(() => {
    onRoom({ left: roomLeft, right: roomRight });
  }, [roomLeft, roomRight, onRoom]);

  /* ---- moving a card ---------------------------------------------------- */

  function deskPoint(clientX: number, clientY: number): { x: number; y: number } {
    const base = desk.current?.getBoundingClientRect();
    return { x: clientX - (base?.left ?? 0), y: clientY - (base?.top ?? 0) };
  }

  /* Which side and how far down a card let go here would land: beside the column
     on the side of the pointer, above the first card whose middle is below it.
     Measured against the other cards as they stand without it, so the answer
     does not flicker as they make room. */
  function landing(key: PanelKey, x: number, y: number): { side: Side; index: number } {
    const own = placed.find((item) => item.key === key)?.side ?? "right";
    let side = own;
    if (both && lanes) {
      const middle = (lanes.left.x + lanes.left.w + lanes.right.x) / 2;
      side = x < middle ? "left" : "right";
    }
    const rest = placed.filter((item) => item.key !== key);
    const keys = keysOn(rest, side);
    if (!lanes) return { side, index: keys.length };
    const { spots } = arrange(rest, lanes, sizeOf, rank, widest);
    const index = keys.findIndex((other) => {
      const spot = spots.get(other);
      return spot !== undefined && y < spot.y + spot.h / 2;
    });
    return { side, index: index < 0 ? keys.length : index };
  }

  function pickUp(key: PanelKey, clientX: number, clientY: number): void {
    const spot = layout?.spots.get(key);
    if (!spot) return;
    const point = deskPoint(clientX, clientY);
    touch(key);
    setHeld({
      key,
      x: point.x,
      y: point.y,
      grabX: point.x - spot.x,
      grabY: point.y - spot.y,
      w: spot.w,
      h: spot.h,
      ...landing(key, point.x, point.y),
    });
  }

  /* The card follows the pointer, but not off the desk: a card dragged to the
     edge of the window stays whole on it. */
  function carry(clientX: number, clientY: number): void {
    if (!held) return;
    const point = deskPoint(clientX, clientY);
    const bounds = desk.current?.getBoundingClientRect();
    if (bounds) {
      point.x = Math.min(Math.max(point.x, held.grabX), bounds.width - held.w + held.grabX);
      point.y = Math.min(Math.max(point.y, held.grabY), bounds.height - held.h + held.grabY);
    }
    const target = landing(held.key, point.x, point.y);
    setHeld({ ...held, ...point, ...target });
  }

  function letGo(): void {
    if (!held) return;
    onArrange(moved(placed, held.key, held.side, held.index));
    setHeld(null);
  }

  /* Escape puts a card in hand back where it came from, and does nothing else. */
  useEffect(() => {
    if (!held) return;
    const cancel = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      setHeld(null);
    };
    window.addEventListener("keydown", cancel, true);
    return () => window.removeEventListener("keydown", cancel, true);
  }, [held]);

  function nudge(key: PanelKey, way: Nudge): void {
    const item = placed.find((card) => card.key === key);
    if (!item) return;
    const at = keysOn(placed, item.side).indexOf(key);
    let side = item.side;
    let index = at;
    if (way === "up") index = Math.max(at - 1, 0);
    else if (way === "down") index = at + 1;
    else if (way === "across") side = otherSide(item.side);
    else side = way;
    if (side !== item.side) index = Number.POSITIVE_INFINITY;
    if (side === item.side && index === at) return;
    touch(key);
    onArrange(moved(placed, key, side, index));
  }

  const slot = held ? layout?.spots.get(held.key) : undefined;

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
        ref={desk}
        className="desk"
        data-left={placed.some((item) => item.side === "left") ? "open" : undefined}
        data-right={placed.some((item) => item.side === "right") ? "open" : undefined}
        data-travel={travel}
        data-holding={held ? "" : undefined}
        data-desk-outside=""
      >
        <div ref={leftSide} className="desk__side desk__side--left" data-desk-outside="" />
        {children}
        <div ref={rightSide} className="desk__side desk__side--right" data-desk-outside="" />

        {inline && layout && (
          <div className="desk__cards">
            {slot && <div className="desk__slot" style={placeAt(slot)} aria-hidden="true" />}
            {shown.map((item) => {
              const card = byKey.get(item.key);
              const spec = card?.spec;
              /* A card on its way out has no spot: it leaves from where it was. */
              const spot = item.leaving ? undefined : layout.spots.get(item.key);
              if (!item.leaving && !spot) return null;
              const inHand = held?.key === item.key;
              const at: Box | undefined = inHand
                ? { x: held.x - held.grabX, y: held.y - held.grabY, w: held.w, h: held.h }
                : spot;
              return (
                <DeskCard
                  key={item.key}
                  cardKey={item.key}
                  side={item.side}
                  spec={spec}
                  at={at}
                  folded={!inHand && Boolean(spot?.folded)}
                  leaving={item.leaving}
                  inHand={inHand}
                  movable={both}
                  onClose={() => onCloseCard(item.key)}
                  onMeasure={measured}
                  onTouch={touch}
                  onFinished={finished}
                  onPickUp={(x, y) => pickUp(item.key, x, y)}
                  onCarry={carry}
                  onLetGo={letGo}
                  onDrop={() => setHeld(null)}
                  onNudge={(way) => nudge(item.key, way)}
                />
              );
            })}
          </div>
        )}
      </div>
      {!inline && <DeskSheet card={cards.at(-1) ?? null} onClose={onCloseCard} />}
    </dialog>
  );
}

function DeskCard({
  cardKey,
  side,
  spec,
  at,
  folded,
  leaving,
  inHand,
  movable,
  onClose,
  onMeasure,
  onTouch,
  onFinished,
  onPickUp,
  onCarry,
  onLetGo,
  onDrop,
  onNudge,
}: {
  cardKey: PanelKey;
  side: Side;
  /* Undefined once it is closing: it keeps showing what it last showed. */
  spec: CardSpec | undefined;
  /* Where it is drawn; undefined once it is closing, when it stays put. */
  at: Box | undefined;
  folded: boolean;
  leaving: boolean;
  inHand: boolean;
  /* Whether there is another side to move it to. */
  movable: boolean;
  onClose: () => void;
  onMeasure: (key: PanelKey, size: Size, now: boolean) => void;
  onTouch: (key: PanelKey) => void;
  onFinished: (key: PanelKey) => void;
  onPickUp: (clientX: number, clientY: number) => void;
  onCarry: (clientX: number, clientY: number) => void;
  onLetGo: () => void;
  onDrop: () => void;
  onNudge: (way: Nudge) => void;
}) {
  const titleId = useId();
  const bodyId = useId();
  const panel = useRef<HTMLElement>(null);
  const head = useRef<HTMLElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  /* The row that opened the card, to give focus back to when it closes. */
  const opener = useRef<HTMLElement | null>(null);
  /* A press on the title bar, until it is a drag or a click. */
  const press = useRef<{ x: number; y: number; dragging: boolean } | null>(null);
  /* Where it was last drawn, for leaving from. State that follows a prop. */
  const [place, setPlace] = useState<Box | undefined>(at);
  if (at && !(place && sameBox(at, place))) setPlace(at);
  const where = at ?? place;
  /* Its size moves smoothly only once it has been drawn at its own height, so a
     new card does not grow from nothing as it slides out. */
  const [settled, setSettled] = useState(false);
  const whenMeasured = useLatest(onMeasure);

  /* The browser's Back closes the card, as its Close button does. */
  useBackStep(!leaving, onClose);

  /* How tall the card would be with nothing cut: its title bar, and the whole of
     what it holds. Measured again whenever either changes - a page that loads,
     a section opened inside. */
  useLayoutEffect(() => {
    const card = panel.current;
    const top = head.current;
    const scroller = body.current;
    const inner = content.current;
    if (!card || !top || !scroller || !inner) return;
    const measure = (now: boolean) => {
      const frame = getComputedStyle(card);
      const edges = parseFloat(frame.borderTopWidth) + parseFloat(frame.borderBottomWidth);
      const room = getComputedStyle(scroller);
      const padding = parseFloat(room.paddingTop) + parseFloat(room.paddingBottom);
      const bar = top.offsetHeight;
      whenMeasured.current(
        cardKey,
        { head: bar + edges, full: bar + padding + inner.offsetHeight + edges },
        now,
      );
    };
    measure(false);
    const observer = new ResizeObserver(() => measure(true));
    observer.observe(top);
    observer.observe(inner);
    const frame = window.requestAnimationFrame(() => setSettled(true));
    return () => {
      observer.disconnect();
      window.cancelAnimationFrame(frame);
    };
  }, [cardKey, whenMeasured]);

  /* Into the card when it opens, remembering the row pressed. */
  useEffect(() => {
    const active = document.activeElement;
    if (active instanceof HTMLElement && !panel.current?.contains(active)) opener.current = active;
    heading.current?.focus({ preventScroll: true });
  }, []);

  /* Back to that row when it closes, unless the reader has already moved on. */
  useEffect(() => {
    if (!leaving) return;
    const back = opener.current;
    opener.current = null;
    const active = document.activeElement;
    const lost = active === null || active === document.body || Boolean(panel.current?.contains(active));
    if (back && back.isConnected && lost) back.focus({ preventScroll: true });
  }, [leaving]);

  if (!where) return null;

  const across = otherSide(side);

  const onHeadDown = (event: ReactPointerEvent<HTMLElement>) => {
    if (leaving || event.button !== 0) return;
    if ((event.target as Element).closest("button")) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    press.current = { x: event.clientX, y: event.clientY, dragging: false };
  };

  const onHeadMove = (event: ReactPointerEvent<HTMLElement>) => {
    const begun = press.current;
    if (!begun) return;
    if (!begun.dragging) {
      if (Math.hypot(event.clientX - begun.x, event.clientY - begun.y) < DRAG_AFTER) return;
      begun.dragging = true;
      onPickUp(begun.x, begun.y);
    }
    onCarry(event.clientX, event.clientY);
  };

  const onHeadUp = () => {
    const begun = press.current;
    press.current = null;
    if (!begun) return;
    if (begun.dragging) onLetGo();
    else if (folded) onTouch(cardKey);
  };

  const onHeadCancel = () => {
    const begun = press.current;
    press.current = null;
    if (begun?.dragging) onDrop();
  };

  const onMoveKey = (event: ReactKeyboardEvent<HTMLButtonElement>) => {
    const way = NUDGE_KEYS[event.key];
    if (!way) return;
    event.preventDefault();
    onNudge(way);
  };

  return (
    <aside
      ref={panel}
      id={cardId(cardKey)}
      className={`desk-card desk-card--${side}`}
      data-state={leaving ? "leaving" : "open"}
      data-folded={folded ? "" : undefined}
      data-held={inHand ? "" : undefined}
      data-settled={settled ? "" : undefined}
      aria-labelledby={titleId}
      style={placeAt(where)}
      onPointerDownCapture={(event) => {
        if (!leaving && !(event.target as Element).closest("button")) onTouch(cardKey);
      }}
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
        if (event.target === event.currentTarget && leaving) onFinished(cardKey);
      }}
    >
      <header
        ref={head}
        className="desk-card__head"
        onPointerDown={onHeadDown}
        onPointerMove={onHeadMove}
        onPointerUp={onHeadUp}
        onPointerCancel={onHeadCancel}
        onLostPointerCapture={onHeadCancel}
      >
        <CardTitles spec={spec} titleId={titleId} heading={heading} />
        <div className="desk-card__tools">
          {folded && (
            <button
              className="desk-card__tool"
              type="button"
              onClick={() => onTouch(cardKey)}
              aria-expanded={false}
              aria-controls={bodyId}
              aria-label="Show this card"
              title="Show this card"
            >
              <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
                <path
                  d="M5 8l5 5 5-5"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          )}
          {movable && (
            <button
              className="desk-card__tool"
              type="button"
              onClick={() => onNudge("across")}
              onKeyDown={onMoveKey}
              aria-label={`Move to the ${across} side`}
              aria-keyshortcuts="ArrowUp ArrowDown ArrowLeft ArrowRight"
              title={`Move to the ${across} side. Or drag the title, or use the arrow keys.`}
            >
              <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
                <path
                  d="M3.5 7h12m-3-3 3 3-3 3M16.5 13h-12m3-3-3 3 3 3"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          )}
          <button className="desk-card__tool" type="button" onClick={onClose} aria-label="Close" title="Close">
            <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
              <path d="M5 5l10 10M15 5L5 15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
          </button>
        </div>
      </header>
      <div className="desk-card__body" id={bodyId} ref={body} inert={folded}>
        <div className="desk-card__content" ref={content}>
          <CardBody spec={spec} />
        </div>
      </div>
    </aside>
  );
}

/* A closing card is given no spec, and these two then skip drawing again, so it
   leaves showing what it showed - nothing has to be kept aside for it. */
function keepWhenClosing(prior: { spec?: CardSpec }, next: { spec?: CardSpec }): boolean {
  return next.spec === undefined || prior.spec === next.spec;
}

const CardTitles = memo(function CardTitles({
  spec,
  titleId,
  heading,
}: {
  spec?: CardSpec;
  titleId: string;
  heading: Ref<HTMLHeadingElement>;
}) {
  return (
    <div className="desk-card__titles">
      <h2 className="desk-card__title" id={titleId} ref={heading} tabIndex={-1}>
        {spec?.title}
      </h2>
      {spec?.subtitle && <p className="desk-card__subtitle">{spec.subtitle}</p>}
    </div>
  );
}, keepWhenClosing);

const CardBody = memo(function CardBody({ spec }: { spec?: CardSpec }) {
  return <>{spec?.body}</>;
}, keepWhenClosing);

/* A phone: one card at a time, as a sheet from the bottom over the column. */
function DeskSheet({ card, onClose }: { card: OpenCard | null; onClose: (key: PanelKey) => void }) {
  /* The card shown, kept while its sheet plays its way out. State that follows a
     prop, taken again only when a different card opens. */
  const [kept, setKept] = useState(card);
  if (card && card.key !== kept?.key) setKept(card);
  const shown = card ?? kept;
  return (
    <Overlay
      open={card !== null}
      onClose={() => shown && onClose(shown.key)}
      title={shown?.spec.title ?? ""}
      subtitle={shown?.spec.subtitle}
      size="md"
    >
      {card?.spec.body}
    </Overlay>
  );
}
