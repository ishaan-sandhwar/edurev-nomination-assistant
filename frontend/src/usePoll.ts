/* Keep a queue current without making the screen twitch.
 *
 * A reviewer with the portal open while a student submits should see the new
 * nomination arrive. Polling is the right mechanism here - the alternative is a
 * websocket, which is a connection to keep alive and a reconnect path to get
 * right, for a queue that changes a few times an hour.
 *
 * Two things keep it cheap. It stops while the tab is hidden, so ten open tabs
 * on a demo laptop are not ten pollers. And the caller decides whether the answer
 * changed, so a poll that finds nothing new commits no state and triggers no
 * render - which is what stops the list flickering under someone's cursor.
 */

import { useEffect, useRef } from "react";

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

/** Run `tick` every `everyMs`, immediately on mount, paused while tab is hidden. */
export function usePoll(tick: () => void | Promise<void>, everyMs = 4000): void {
  const latest = useLatest(tick);

  useEffect(() => {
    let timer: number | undefined;
    let stopped = false;

    /* `force` marks the first load. Gating that on visibility was a bug: a tab
       that loads in the background fetched nothing at all and sat empty until a
       visibility event happened to fire. Only the repeat ticks pause. */
    const run = async (force = false) => {
      if (stopped) return;
      if (!force && document.visibilityState !== "visible") return;
      await latest.current();
    };

    const start = () => {
      window.clearInterval(timer);
      timer = window.setInterval(run, everyMs);
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        void run(true);
        start();
      } else {
        window.clearInterval(timer);
      }
    };

    void run(true);
    start();
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      stopped = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [everyMs, latest]);
}

/** True when two lists differ in a way worth re-rendering for. */
export function changed<T>(before: T[], after: T[], key: (item: T) => string): boolean {
  if (before.length !== after.length) return true;
  return before.some((item, index) => key(item) !== key(after[index]));
}
