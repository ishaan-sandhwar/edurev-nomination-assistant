/* The four-state glyph grammar.
 *
 * Shape carries the state and colour only reinforces it, so a criterion stays
 * readable in greyscale, in a printout, and for a colour-blind reader. This is
 * the one visual device the whole interface is built on: the system reports four
 * states, not two, and "not supplied" must never look like "failed".
 */

import type { RequirementStatus } from "../api/types";

const SHAPES: Record<RequirementStatus, React.ReactNode> = {
  met: <path d="M6 .6 11.4 6 6 11.4.6 6Z" fill="currentColor" />,
  unmet: <path d="M6 .8 11.6 11.2H.4Z" fill="currentColor" />,
  unknown: <circle cx="6" cy="6" r="4.4" fill="none" stroke="currentColor" strokeWidth="1.6" />,
  not_applicable: <rect x="1" y="5.3" width="10" height="1.4" fill="currentColor" />,
  advisory: <circle cx="6" cy="6" r="2" fill="currentColor" />,
};

const COLOURS: Record<RequirementStatus, string> = {
  met: "var(--met)",
  unmet: "var(--gap)",
  unknown: "var(--unknown)",
  not_applicable: "var(--ink-faint)",
  advisory: "var(--ink-soft)",
};

/* Spoken aloud by a screen reader in place of the shape. */
const LABELS: Record<RequirementStatus, string> = {
  met: "met",
  unmet: "gap",
  unknown: "not supplied",
  not_applicable: "not applicable",
  advisory: "note",
};

interface GlyphProps {
  status: RequirementStatus;
  size?: number;
}

export function Glyph({ status, size = 11 }: GlyphProps) {
  return (
    <svg
      viewBox="0 0 12 12"
      width={size}
      height={size}
      role="img"
      aria-label={LABELS[status]}
      style={{ color: COLOURS[status], display: "block", flex: "none" }}
    >
      {SHAPES[status]}
    </svg>
  );
}

export const GLYPH_COLOURS = COLOURS;
