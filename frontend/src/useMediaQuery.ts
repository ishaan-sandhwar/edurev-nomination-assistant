/* Whether a CSS media query matches now, kept current as the window changes.
 *
 * For the few places where the width changes what is rendered, not only how it
 * looks - the reviewer's desk opens its cards beside the column on a wide
 * screen and as sheets from the bottom on a narrow one. Everything else is CSS. */

import { useCallback, useSyncExternalStore } from "react";

export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback(
    (onChange: () => void) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    [query],
  );
  const current = useCallback(() => window.matchMedia(query).matches, [query]);
  return useSyncExternalStore(subscribe, current, () => false);
}
