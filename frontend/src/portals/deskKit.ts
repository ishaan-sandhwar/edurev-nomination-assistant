/* The reviewer's desk as a column between two cards (3 December 2026).
 *
 * The idea, as it was asked for: open a nomination from the list and a tall,
 * narrow column - upright like a phone, not a picture of one - opens over the
 * list with only what a reviewer needs at a glance: whose it is, what is claimed,
 * whether each page was opened on its issuer's site and carries the nomination's
 * name. Everything else is a row in the column, and a row opens a card beside it:
 * what is about the student to the left, what is about the pages to the right.
 * That is where a card goes while its side has room; a side that is full sends it
 * to the other one (5 December 2026, deskLayout.ts), and a reviewer may move any
 * card themselves.
 *
 * This file holds the rules, not the drawing: which side a card opens on, and the
 * one-line answers the column shows. Each line is a comparison or a fact about a
 * page, phrased with the words the cards themselves use, and none of them is a
 * verdict on a page or a person (design rules §2, rules 2 and 8).
 */

import type {
  CheckPoint,
  CheckRecord,
  ExtractionResult,
  HistoryEntry,
  Identity,
  IssuerCapture,
  NoteReading,
  NotCheckedEntry,
  PriorClaimReport,
  RecordMatch,
} from "../api/types";
import { alertsIn } from "../components/alertKit";
import { printedNameOf, sameName } from "../components/nameKit";
import { whenDay } from "./Shared";

export type Side = "left" | "right";

/* Every card the column can open. A page is named by its document id. */
export type PanelKey =
  | "student"
  | "checks"
  | "words"
  | "history"
  | "committee"
  | "packet"
  | "send"
  | "pages"
  | `page:${string}`;

/* About the student and the claim: the left. About the pages, and the forms that
   send the nomination somewhere: the right, where the decision box opens too. */
const LEFT: ReadonlySet<string> = new Set(["student", "checks", "words", "history", "committee"]);

export function sideOf(key: PanelKey): Side {
  return LEFT.has(key) ? "left" : "right";
}

export function otherSide(side: Side): Side {
  return side === "left" ? "right" : "left";
}

/* Where a card opens: on its own side while that side has room for it, else on
   the other side if that one has. With both full, the cards of one side share
   its height - the side holding fewer, so each is squeezed least; its own side
   when they hold as many. */
export function sideFor(
  key: PanelKey,
  room: Record<Side, boolean>,
  holding: Record<Side, number>,
): Side {
  const own = sideOf(key);
  const other = otherSide(own);
  if (room[own]) return own;
  if (room[other]) return other;
  return holding[other] < holding[own] ? other : own;
}

/* The element id of a card, for the row that opened it to point at. A page's key
   carries its document id, which is not guaranteed to be a valid id on its own. */
export function cardId(key: PanelKey): string {
  return `desk-card-${key.replace(/[^A-Za-z0-9_-]/g, "-")}`;
}

export function pageKey(documentId: string): PanelKey {
  return `page:${documentId}`;
}

/* The document a page card shows, or null for any other card. */
export function pageOf(key: PanelKey | null): string | null {
  return key && key.startsWith("page:") ? key.slice("page:".length) : null;
}

/* Which way the column's contents arrive: from below on opening it from the
   list, from the side it was stepped towards with Previous and Next. */
export type Travel = "open" | "next" | "previous";

export type Tone = "met" | "unknown" | "gap" | "pending";

/* One line in the column: the sign beside the words, never the sign alone. */
export interface Line {
  sign: string;
  text: string;
  tone: Tone;
}

/* Whether the name and number the student gave match the record. The record is
   the sample one this prototype holds until the University grants a read of UMS,
   and the words say which: a line saying "UMS" over the sample would report a
   check nobody made. */
export function recordLine(identity: Identity | undefined, match: RecordMatch | undefined): Line | null {
  if (!identity?.is_supplied) {
    return { sign: "⚠️", text: "No name or number given", tone: "unknown" };
  }
  const onUms = match?.record_source === "ums";
  const compared = Boolean(match && !match.summary.no_record_available);
  const differs = compared && match ? match.fields.filter((item) => item.outcome === "differs").length : 0;
  const allMatch =
    compared && match !== undefined && differs === 0 && match.summary.matched === match.summary.total;
  if (allMatch) {
    return { sign: "✅", text: onUms ? "Matches UMS" : "Matches the sample record", tone: "met" };
  }
  if (differs > 0) {
    return { sign: "⚠️", text: `Differs from ${onUms ? "UMS" : "the sample record"}`, tone: "unknown" };
  }
  return null;
}

/* The issuer's own page this system opened for a document, if it opened one. */
export function captureFor(
  reading: ExtractionResult,
  captures: IssuerCapture[],
): IssuerCapture | undefined {
  return (
    captures.find((capture) => capture.document_id === reading.document_id) ??
    reading.verification?.capture ??
    undefined
  );
}

/* What the issuer's site has to say about a page: opened there, confirmed there,
   still to be checked there, or nothing to check it on. The badge is the server's
   own wording, which a test reads for verdict language. */
export function issuerLine(
  reading: ExtractionResult,
  captures: IssuerCapture[],
  given: Record<string, NotCheckedEntry> | undefined,
): Line | null {
  const check = reading.verification;
  if (!check) return null;
  if (captureFor(reading, captures)) {
    return { sign: "✅", text: "Opened on the issuer's site", tone: "met" };
  }
  if (check.outcome === "confirmed") {
    return { sign: "✅", text: check.badge, tone: "met" };
  }
  if (check.accepts_link) {
    return given?.[reading.document_id]
      ? { sign: "📝", text: "Not checked on the issuer's site - the student gave a reason", tone: "unknown" }
      : { sign: "⏳", text: "Not checked on the issuer's site", tone: "unknown" };
  }
  return check.badge ? { sign: "", text: check.badge, tone: "pending" } : null;
}

/* Whether a page carries the name on the nomination: the name printed on it,
   or - where none could be read - the issuer's page showing it. */
export function nameLine(
  reading: ExtractionResult,
  stated: string,
  capture: IssuerCapture | undefined,
): Line | null {
  if (!stated.trim()) return null;
  const printed = printedNameOf(reading.fields ?? [], reading.dossier);
  if (printed) {
    return sameName(stated, printed)
      ? { sign: "✅", text: "Same name as the nomination", tone: "met" }
      : { sign: "⚠️", text: "Not the name on the nomination", tone: "unknown" };
  }
  if (capture?.names_student) {
    return { sign: "✅", text: "The nomination's name is on the issuer's page", tone: "met" };
  }
  return { sign: "", text: "No name on the page", tone: "pending" };
}

/* A page with something on it that must not wait to be found (alertKit): an AI
   tool's label in the file, a blank picture. The card says what; this says where. */
export function alertLine(reading: ExtractionResult): Line | null {
  const alerts = alertsIn([reading]);
  if (alerts.length === 0) return null;
  const loud = alerts[0].tone === "gap";
  return { sign: loud ? "❗" : "⚠️", text: "Look at this page first", tone: loud ? "gap" : "unknown" };
}

/* A page some earlier nomination already holds. A record, never a rule - the
   criteria do not say whether one achievement may back two benefits - so it is
   said in the plain tone the Earlier use panel uses, with no alarm colour. */
export function earlierLine(documentId: string, prior: PriorClaimReport | undefined): Line | null {
  const found = prior?.documents?.find(
    (item) => item.document_id === documentId && item.has_prior_use,
  );
  return found ? { sign: "🔁", text: "Also in an earlier nomination", tone: "pending" } : null;
}

/* How many points to verify are done: ticked by someone, or settled by the
   system. The column's line and the list in its card count the same way. */
export function doneCount(points: CheckPoint[], checks: Record<string, CheckRecord>): number {
  return points.filter((point) => checks[point.code] || point.settled_by).length;
}

/* The longest preview of the student's words the column ever holds; the row shows
   one line of it and the card shows all of it. */
const PREVIEW_CHARS = 160;

/* The first words of what the student wrote: the description, else the note. */
export function wordsPreview(description: string | undefined, note: NoteReading | undefined): string {
  const text = (description?.trim() || note?.text?.trim() || "").replace(/\s+/g, " ");
  return text.length > PREVIEW_CHARS ? `${text.slice(0, PREVIEW_CHARS)}…` : text;
}

/* How many moves the nomination has made, and when the last one was. */
export function historyLine(entries: HistoryEntry[]): string {
  if (entries.length === 0) return "Not moved yet";
  const last = entries[entries.length - 1];
  return `${entries.length} ${entries.length === 1 ? "move" : "moves"} · last ${whenDay(last.at)}`;
}
