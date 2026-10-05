/* What the analytics charts share that is not a component: the outcome keys, their
 * signs and colours, and the few formatters every chart and table uses. Kept apart
 * from Charts.tsx so that file exports components only. */

import type { Outcome, Stage } from "../api/types";

export interface Segment {
  key: string;
  label: string;
  /* A sign read with the colour, so a state is never colour alone. */
  glyph: string;
  tone: string;
}

/* The sign each state wears, everywhere it is shown - a badge, the queue, a
   chart's key. Read with the word beside it, never instead of it. */
export const SIGN = {
  draft: "📝",
  review: "⏳",
  accepted: "✅",
  hold: "⏸️",
  returned: "↩️",
  rejected: "❌",
} as const;

/* The sign beside each stage's word, the same one the charts use. */
export const STAGE_SIGN: Record<Stage, string> = {
  draft: SIGN.draft,
  committee_review: SIGN.review,
  incharge_review: SIGN.review,
  accepted: SIGN.accepted,
  returned: SIGN.returned,
  rejected: SIGN.rejected,
  on_hold: SIGN.hold,
};

/* The five outcomes, in the order every stacked bar and legend lists them: from
   accepted to rejected, so a bar reads left to right from good to bad. */
export const OUTCOME_SEGMENTS: Segment[] = [
  { key: "accepted", label: "Accepted", glyph: SIGN.accepted, tone: "good" },
  { key: "in_review", label: "In review", glyph: SIGN.review, tone: "neutral" },
  { key: "on_hold", label: "On hold", glyph: SIGN.hold, tone: "warning" },
  { key: "returned", label: "Returned", glyph: SIGN.returned, tone: "serious" },
  { key: "rejected", label: "Rejected", glyph: SIGN.rejected, tone: "critical" },
];

export const OUTCOME_LABEL: Record<Outcome, string> = {
  accepted: "Accepted",
  rejected: "Rejected",
  returned: "Returned for changes",
  on_hold: "On hold",
  in_review: "In review",
};

export function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

export function days(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : `${value.toFixed(1)} d`;
}

/* Clean axis steps: 0 and up to five round values covering the peak. */
export function niceTicks(peak: number): number[] {
  const raw = peak / 4;
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(1, raw)));
  const step = [1, 2, 5, 10].map((m) => m * magnitude).find((candidate) => candidate >= raw) ?? magnitude * 10;
  const ticks: number[] = [];
  for (let value = 0; value <= peak + step - 1e-9; value += step) ticks.push(Math.round(value));
  return ticks.length > 1 ? ticks : [0, Math.max(1, Math.ceil(peak))];
}

/* How many of a list of nominations stand at each outcome - the student's own list,
   a reviewer's queue. Drafts are nobody's decision yet and are not counted. */
export function outcomeCounts(stages: Stage[]): Record<string, number> {
  const counts: Record<string, number> = {
    accepted: 0,
    in_review: 0,
    on_hold: 0,
    returned: 0,
    rejected: 0,
  };
  for (const stage of stages) {
    if (stage === "committee_review" || stage === "incharge_review") counts.in_review += 1;
    else if (stage !== "draft") counts[stage] += 1;
  }
  return counts;
}
