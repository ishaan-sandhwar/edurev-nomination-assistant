/* Light or dark, chosen by the person and remembered in this browser.
 *
 * Light is the default: the portal sits beside the University's own white pages.
 * The choice is a per-viewer convenience, so it lives in localStorage, and every
 * read and write is guarded - a private window or blocked storage just means the
 * choice is not remembered, never that the page breaks.
 */

import { useCallback, useState } from "react";

export type Theme = "light" | "dark";

const KEY = "edurev.theme";

export function storedTheme(): Theme {
  try {
    return window.localStorage.getItem(KEY) === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    window.localStorage.setItem(KEY, theme);
  } catch {
    /* Not remembered; still applied for this page. */
  }
}

export function useTheme(): [Theme, (next: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(() => storedTheme());
  const choose = useCallback((next: Theme) => {
    applyTheme(next);
    setTheme(next);
  }, []);
  return [theme, choose];
}
