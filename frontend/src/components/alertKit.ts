/* Which findings about a page are raised to the top, and how they read there.
 * Kept apart from the component so both it and a file card can use them. */

import type { ExtractionResult } from "../api/types";
import { documentTypeLabel } from "../plain";

export type Tone = "gap" | "unknown";

/* Which findings are raised to the top, and how loudly. Red only for the label an
   AI tool wrote into a file; amber for everything else worth a closer look. */
export const RAISED: Record<string, Tone> = {
  AI_TOOL_MARK: "gap",
  BLANK_PICTURE: "unknown",
  INSTRUCTION_PATTERN: "unknown",
  HIDDEN_CHARACTERS: "unknown",
};

export interface Alert {
  key: string;
  tone: Tone;
  headline: string;
  message: string;
  page: string;
}

/* The first sentence carries the finding; the rest explains it. */
function headlineOf(message: string): string {
  const end = message.search(/\.\s/);
  return end > 0 ? message.slice(0, end + 1) : message;
}

export function alertsIn(readings: ExtractionResult[]): Alert[] {
  const alerts: Alert[] = [];
  readings.forEach((reading, index) => {
    for (const flag of reading.flags ?? []) {
      const tone = RAISED[flag.code];
      if (!tone) continue;
      alerts.push({
        key: `${reading.document_id || index}:${flag.code}`,
        tone,
        headline: headlineOf(flag.message),
        message: flag.message,
        page: `Document ${index + 1}: ${documentTypeLabel(reading.document_type)}`,
      });
    }
  });
  // The loud ones first.
  return alerts.sort((a, b) => (a.tone === b.tone ? 0 : a.tone === "gap" ? -1 : 1));
}
