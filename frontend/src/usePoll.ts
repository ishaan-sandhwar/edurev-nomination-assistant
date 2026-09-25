/* Keep a queue current without making the screen twitch.
 *
 * A reviewer with the portal open while a student submits should see the new
 * nomination arrive. Polling is the right mechanism here - the alternative is a
 * websocket, which is a connection to keep alive and a reconnect path to get
 * right, for a queue that changes a few times an hour.
 *
 * Three things keep it cheap. It stops while the tab is hidden, so ten open tabs
 * on a demo laptop are not ten pollers. The caller decides whether the answer
 * changed, so a poll that finds nothing new commits no state and triggers no
 * render - which is what stops the list flickering under someone's cursor. And a
 * page nobody is using slows down: after two minutes without a click, a key or a
 * touch it asks every thirty seconds instead of every four, and the first
 * interaction brings it straight back. Measured on 25 September 2026, one portal
 * process answers about 430 queue reads a second (scripts/load_test.py, design
 * rules §6); at four seconds each open page costs a quarter of a read a second, so
 * the idle slow-down is what lets most of a school keep the page open at once.
 */

import { useEffect, useRef } from "react";

/* How often a page someone is using asks, how often an idle one does, and how
   long without an interaction counts as idle. */
const ACTIVE_MS = 4000;
const IDLE_MS = 30000;
const IDLE_AFTER_MS = 120000;

/* A value the poll callback needs to read but must not restart for.
 *
 * Written from an effect rather than during render. Assigning to a ref while
 * rendering is a side effect in a place React is allowed to discard or replay,
 * and the linter is right to object. The commit-phase write is early enough for
 * every reader here: the soonest anything reads one of these is the next timer
 * tick, seconds later. */
export function useLatest<T>(value: T): { readonly current: T } {
  const ref = useRef(value);
  useEffect(() => {
    ref.current = value;
  });
  return ref;
}

/** Run `tick` every `everyMs` while the page is in use, every thirty seconds once
    it has sat idle for two minutes, immediately on mount, and never while hidden. */
export function usePoll(tick: () => void | Promise<void>, everyMs = ACTIVE_MS): void {
  const latest = useLatest(tick);

  useEffect(() => {
    let timer: number | undefined;
    let stopped = false;
    let lastActive = Date.now();
    let idle = false;

    /* `force` marks the first load. Gating that on visibility was a bug: a tab
       that loads in the background fetched nothing at all and sat empty until a
       visibility event happened to fire. Only the repeat ticks pause. */
    const run = async (force = false) => {
      if (stopped) return;
      if (!force && document.visibilityState !== "visible") return;
      const nowIdle = Date.now() - lastActive > IDLE_AFTER_MS;
      if (nowIdle !== idle) {
        idle = nowIdle;
        start();
      }
      await latest.current();
    };

    function start(): void {
      window.clearInterval(timer);
      timer = window.setInterval(run, idle ? Math.max(everyMs, IDLE_MS) : everyMs);
    }

    /* Any interaction makes the page active again, and an idle one catches up at
       once rather than at its next slow tick. */
    const onActivity = () => {
      lastActive = Date.now();
      if (idle) {
        idle = false;
        void run(true);
        start();
      }
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        lastActive = Date.now();
        idle = false;
        void run(true);
        start();
      } else {
        window.clearInterval(timer);
      }
    };

    void run(true);
    start();
    document.addEventListener("visibilitychange", onVisibility);
    for (const name of ["pointerdown", "keydown", "wheel", "touchstart"] as const) {
      window.addEventListener(name, onActivity, { passive: true });
    }

    return () => {
      stopped = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
      for (const name of ["pointerdown", "keydown", "wheel", "touchstart"] as const) {
        window.removeEventListener(name, onActivity);
      }
    };
  }, [everyMs, latest]);
}

/** True when two lists differ in a way worth re-rendering for. */
export function changed<T>(before: T[], after: T[], key: (item: T) => string): boolean {
  if (before.length !== after.length) return true;
  return before.some((item, index) => key(item) !== key(after[index]));
}
