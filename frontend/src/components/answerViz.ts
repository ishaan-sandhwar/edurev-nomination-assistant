/* How an assistant's answer table is best shown: as tiles, as stacked outcome
 * bars, as plain bars - or only as a table when nothing in it is a number worth
 * drawing. Kept apart from the component so the choice is plain code, testable
 * on its own, and the component only renders it.
 *
 * The table always stays one click away: a chart picks the rows that fit on a
 * screen, the table has every row the server sent.
 */

import { SIGN, type Segment } from "./chartKit";

export type AnswerTable = { title: string; columns: string[]; rows: string[][]; total: number };

export type AnswerView =
  | { kind: "tiles"; tiles: { label: string; value: string }[] }
  | {
      kind: "stacked";
      segments: Segment[];
      rows: { key: string; label: string; values: Record<string, number>; endLabel: string }[];
    }
  | {
      kind: "bars";
      measure: string;
      percent: boolean;
      rows: { key: string; label: string; value: number }[];
    }
  | { kind: "table" };

/* Outcome columns by the words the server heads them with, in the order the
   portal's outcome bars read: good to bad. */
const OUTCOME_COLUMNS: { test: RegExp; segment: Segment }[] = [
  { test: /^(accepted|passed on)/i, segment: { key: "good", label: "Accepted or passed on", glyph: SIGN.accepted, tone: "good" } },
  { test: /^in review/i, segment: { key: "neutral", label: "In review", glyph: SIGN.review, tone: "neutral" } },
  { test: /^(on hold|put on hold|held)/i, segment: { key: "warning", label: "On hold", glyph: SIGN.hold, tone: "warning" } },
  { test: /^returned/i, segment: { key: "serious", label: "Returned", glyph: SIGN.returned, tone: "serious" } },
  { test: /^rejected/i, segment: { key: "critical", label: "Rejected", glyph: SIGN.rejected, tone: "critical" } },
];

/* What a stacked bar's outcome columns do not count yet: in review, or a draft. */
const REST: Segment = { key: "rest", label: "Not decided yet", glyph: SIGN.review, tone: "neutral" };
const SUBMITTED = /^(submitted|nominations submitted)$/i;

/* Columns that count the thing a reader asked about, preferred for a plain bar. */
const MEASURE_WORDS = /(submitted|nominations|times|count|total|students|applied|on desk|waiting|registered|accepted)/i;
/* Numbers that are names, not amounts: a registration number is not a quantity. */
const NOT_A_MEASURE = /(number|\bid\b|code|year|phone|mobile)/i;

/* Most a chart shows; the rest is in the table. */
const MOST_ROWS = 10;
const MOST_TILES = 8;

/* "12", "1,204", "78%", "4.5 d" as a number; anything else as null. */
export function asNumber(cell: string): number | null {
  const text = (cell ?? "").trim().replace(/,/g, "");
  const match = text.match(/^(-?\d+(?:\.\d+)?)\s*(%|d|days?)?$/i);
  return match ? Number(match[1]) : null;
}

function numericColumn(rows: string[][], index: number): boolean {
  const filled = rows.map((row) => row[index] ?? "").filter((cell) => cell.trim() !== "");
  return filled.length > 0 && filled.every((cell) => asNumber(cell) !== null);
}

export function viewFor(table: AnswerTable | null): AnswerView {
  if (!table || table.rows.length === 0 || table.columns.length < 2) return { kind: "table" };
  const { columns, rows } = table;

  // "Measure | Value": the key figures, as tiles.
  if (columns.length === 2 && numericColumn(rows, 1)) {
    return {
      kind: "tiles",
      tiles: rows.slice(0, MOST_TILES).map((row) => ({ label: row[0], value: row[1] })),
    };
  }

  const labelIndex = columns.findIndex((_, index) => !numericColumn(rows, index));
  if (labelIndex < 0) return { kind: "table" };
  const numeric = columns
    .map((column, index) => ({ column, index }))
    .filter(
      ({ column, index }) =>
        index !== labelIndex && !NOT_A_MEASURE.test(column) && numericColumn(rows, index),
    );
  if (numeric.length === 0) return { kind: "table" };

  const label = (row: string[], rowIndex: number) => row[labelIndex] || `Row ${rowIndex + 1}`;

  // Two or more outcome columns: one stacked bar per row. Where the table also
  // says how many were submitted, what no outcome column counts yet is its own
  // grey part, so each bar is as long as the row's whole.
  const outcomes = OUTCOME_COLUMNS.map((entry) => ({
    entry,
    columns: numeric.filter(({ column }) => entry.test.test(column)),
  })).filter((found) => found.columns.length > 0);
  if (outcomes.length >= 2) {
    const submitted = numeric.find(({ column }) => SUBMITTED.test(column));
    const segments = outcomes.map((found) => found.entry.segment);
    const shown = rows.slice(0, MOST_ROWS).map((row, rowIndex) => {
      const values: Record<string, number> = {};
      for (const found of outcomes) {
        values[found.entry.segment.key] = found.columns.reduce(
          (sum, { index }) => sum + (asNumber(row[index]) ?? 0),
          0,
        );
      }
      const counted = Object.values(values).reduce((sum, value) => sum + value, 0);
      const whole = submitted ? Math.max(counted, asNumber(row[submitted.index]) ?? 0) : counted;
      if (whole > counted) values.rest = whole - counted;
      return { key: `${rowIndex}`, label: label(row, rowIndex), values, endLabel: String(whole) };
    });
    if (shown.some((row) => row.values.rest) && !segments.some((segment) => segment.key === "rest")) {
      segments.push(REST);
    }
    // A ranking reads by what happened: rows at nought stay in the table only.
    const happened = shown.filter((row) => Number(row.endLabel) > 0);
    if (happened.length > 0) {
      return { kind: "stacked", segments, rows: happened };
    }
  }

  // One measure: the first column that counts what was asked, else the first number.
  const measure = numeric.find(({ column }) => MEASURE_WORDS.test(column)) ?? numeric[0];
  const percent = rows.some((row) => /%\s*$/.test(row[measure.index] ?? ""));
  const bars = rows
    .slice(0, MOST_ROWS)
    .map((row, rowIndex) => ({
      key: `${rowIndex}`,
      label: label(row, rowIndex),
      value: asNumber(row[measure.index]) ?? 0,
    }));
  const nonZero = bars.filter((bar) => bar.value !== 0);
  if (nonZero.length === 0) return { kind: "table" };
  return { kind: "bars", measure: measure.column, percent, rows: nonZero };
}
