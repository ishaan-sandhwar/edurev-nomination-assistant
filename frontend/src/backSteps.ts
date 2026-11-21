/* The browser's Back button takes the step back the portal's own Back and Close
   buttons take. A mouse's back button and a phone's back gesture go through the
   same browser history, so they do too.

   Without this the portal is one history entry: Back left it altogether, from an
   open nomination or a popup alike, and a reviewer who reached for the mouse's
   back button instead of "All nominations" landed outside the portal.

   Every step a person can take back - an open nomination, a tab away from the
   desk's first one, a popup - adds one history entry when it opens. Back closes
   the newest step. Closing a step with the portal's own button removes its entry,
   so the history never holds more of the portal's entries than there are steps
   open, and Back at the desk's first screen leaves the portal as it always did.
   The address never changes: a step is not a page anyone links to. */
import { useEffect } from "react";
import { useLatest } from "./usePoll";

type Step = { id: number; back: () => void };

/* Kept in each entry's state: how many steps were open when it was added. */
const DEPTH_KEY = "portalBackDepth";

const steps: Step[] = [];
let nextId = 1;
/* History moves the portal made itself. Their popstate is not somebody pressing Back. */
let ownMoves = 0;
/* Entries to take off once the render that closed their steps has finished, so
   that steps closing together go back in one move. */
let pendingBack = 0;

function depthOf(state: unknown): number {
  if (state !== null && typeof state === "object" && DEPTH_KEY in state) {
    const depth = (state as Record<string, unknown>)[DEPTH_KEY];
    if (typeof depth === "number" && Number.isInteger(depth) && depth >= 0) return depth;
  }
  return 0;
}

function entryState(depth: number): Record<string, unknown> {
  const current: unknown = window.history.state;
  const kept = current !== null && typeof current === "object" ? current : {};
  return { ...kept, [DEPTH_KEY]: depth };
}

function moveBy(delta: number): void {
  ownMoves += 1;
  window.history.go(delta);
}

function flushBack(): void {
  const count = pendingBack;
  pendingBack = 0;
  if (count > 0) moveBy(-count);
}

function onPopState(event: PopStateEvent): void {
  if (ownMoves > 0) {
    ownMoves -= 1;
    return;
  }
  const depth = depthOf(event.state);
  // Back: every step newer than the entry now showing closes, the newest first.
  while (steps.length > depth) {
    steps.pop()?.back();
  }
  // Forward onto the entry of a step already closed: there is nothing to open
  // again, so the history goes back to where the portal is.
  if (depth > steps.length) moveBy(steps.length - depth);
}

if (typeof window !== "undefined") {
  // The portal decides what is on screen after Back, as its own buttons do; the
  // browser restoring an old scroll position over a different screen would not.
  window.history.scrollRestoration = "manual";
  // A reload keeps the entry's state, but none of the steps it counted.
  if (depthOf(window.history.state) !== 0) window.history.replaceState(entryState(0), "");
  window.addEventListener("popstate", onPopState);
}

function openStep(back: () => void): number {
  const id = nextId;
  nextId += 1;
  steps.push({ id, back });
  if (pendingBack > 0) {
    // A step closed in this same render: its entry is used again rather than
    // taken off and put back.
    pendingBack -= 1;
    window.history.replaceState(entryState(steps.length), "");
  } else {
    window.history.pushState(entryState(steps.length), "");
  }
  return id;
}

function closeStep(id: number): void {
  const index = steps.findIndex((step) => step.id === id);
  if (index === -1) return; // closed by Back, so its entry has already gone
  // A step opened after this one closes with it: a popup goes with its nomination.
  const count = steps.length - index;
  steps.splice(index);
  if (pendingBack === 0) queueMicrotask(flushBack);
  pendingBack += count;
}

/** While `open`, the browser's Back calls `back`, which must close what opened. */
export function useBackStep(open: boolean, back: () => void): void {
  const latest = useLatest(back);
  useEffect(() => {
    if (!open) return;
    const id = openStep(() => latest.current());
    return () => closeStep(id);
  }, [open, latest]);
}
