/* What the reviewer's list and the open nomination share that is not a component:
 * which pile a nomination is in, the order a pile is worked in, what a search
 * matches, and the few words that say where a row stands.
 *
 * Kept apart from Worklist.tsx so that file exports its component only, and so
 * the portal can ask "what comes next" in the same order the list was drawn in.
 */

import type { NominationSummary, RoutingSummary } from "../api/types";
import { spokenCategory } from "../plain";

/* A row's one-line answer to "why is this mine": the student is theirs, or the
   claim is in a domain they cover. Nothing for a nomination in the pool. */
export function routeLabel(routing: RoutingSummary | null | undefined): string | null {
  if (!routing || routing.state !== "assigned") return null;
  if (routing.own_hod) return routing.kind === "admin" ? "Your student · document" : "Your student";
  return routing.domain_label || null;
}

/* The three piles of a desk, and all of them together. */
export type Pile = "todo" | "hold" | "done";
export type WorklistView = Pile | "all";

/* Which pile a nomination is in for the desk looking at it. A hold still inside
   its deadline waits for the student, not for this desk; once the deadline passes
   it is this desk's to decide again. Everything this desk has no move on is done
   as far as this desk goes. */
export function pileOf(item: NominationSummary): Pile {
  if (item.stage === "on_hold" && !item.hold?.ended) return "hold";
  return item.available_actions.length > 0 ? "todo" : "done";
}

export function countPiles(items: NominationSummary[]): Record<WorklistView, number> {
  const counts: Record<WorklistView, number> = { todo: 0, hold: 0, done: 0, all: items.length };
  for (const item of items) counts[pileOf(item)] += 1;
  return counts;
}

/* Oldest first: the one that has waited longest is the one to open first. */
function byWaiting(first: NominationSummary, second: NominationSummary): number {
  return first.updated_at.localeCompare(second.updated_at);
}

/* The hold that ends soonest first. */
function byDeadline(first: NominationSummary, second: NominationSummary): number {
  return (first.hold?.until ?? "").localeCompare(second.hold?.until ?? "");
}

/* Most recently settled first. */
function byNewest(first: NominationSummary, second: NominationSummary): number {
  return second.updated_at.localeCompare(first.updated_at);
}

const ORDER: Record<Pile, (first: NominationSummary, second: NominationSummary) => number> = {
  todo: byWaiting,
  hold: byDeadline,
  done: byNewest,
};

/* One pile in the order it is worked, or every pile: to decide, then on hold,
   then done. The server's moments are ISO text in one timezone, so they sort as
   text. */
export function arrange(items: NominationSummary[], view: WorklistView): NominationSummary[] {
  const piles: Pile[] = view === "all" ? ["todo", "hold", "done"] : [view];
  return piles.flatMap((pile) => items.filter((item) => pileOf(item) === pile).sort(ORDER[pile]));
}

/* Whether a row answers a search: every word typed must be somewhere in the
   student's name, their registration number, the reference, the claim, the
   programme or the category. Case and extra spaces do not matter. */
export function matches(item: NominationSummary, query: string): boolean {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const identity = item.identity;
  const text = [
    identity?.full_name,
    identity?.registration_number,
    identity?.programme,
    item.id,
    item.title,
    spokenCategory(item.category),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return words.every((word) => text.includes(word));
}

/* Whole calendar days from a moment to today, by this browser's clock; null for a
   timestamp that does not parse. */
export function daysSince(iso: string): number | null {
  const then = new Date(iso);
  if (Number.isNaN(then.getTime())) return null;
  const now = new Date();
  const dayOf = (moment: Date) =>
    new Date(moment.getFullYear(), moment.getMonth(), moment.getDate()).getTime();
  /* Rounded, so a day that the clocks changed in still counts as one. */
  return Math.max(0, Math.round((dayOf(now) - dayOf(then)) / 86_400_000));
}

/* Whole calendar days from today to a moment, by this browser's clock: nought for
   later today, negative once the day has gone; null for a timestamp that does not
   parse. */
export function daysUntil(iso: string): number | null {
  const then = new Date(iso);
  if (Number.isNaN(then.getTime())) return null;
  const now = new Date();
  const dayOf = (moment: Date) =>
    new Date(moment.getFullYear(), moment.getMonth(), moment.getDate()).getTime();
  return Math.round((dayOf(then) - dayOf(now)) / 86_400_000);
}

/* How long a hold still has, the way a person counts it: a deadline on the 18th
   is seven days away on the 11th, whatever the hour. Empty when the deadline
   cannot be read. */
export function timeLeft(until: string): string {
  const days = daysUntil(until);
  if (days === null) return "";
  if (days <= 0) return "ends today";
  return days === 1 ? "ends tomorrow" : `${days} days left`;
}

export function shortDay(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/* Where a row stands, as two short lines: the state, and the date under it.
   The server moves `updated_at` only when the nomination moves (or a hold's
   deadline does) - never for a tick or a forward - so for one waiting here it is
   the day it arrived. */
export interface Standing {
  text: string;
  detail: string;
  /* "late" only for a hold whose deadline has passed: the one row that asks for
     this desk before the others. */
  tone: "plain" | "late";
}

export function standingOf(item: NominationSummary): Standing {
  const pile = pileOf(item);
  if (item.stage === "on_hold" && item.hold) {
    /* The day is enough on a row; the opened nomination has the hour. */
    const until = shortDay(item.hold.until) || item.hold.until_label;
    if (item.hold.ended) {
      return { text: "Deadline passed", detail: `was ${until}`, tone: "late" };
    }
    return { text: `On hold until ${until}`, detail: timeLeft(item.hold.until), tone: "plain" };
  }
  const day = shortDay(item.updated_at);
  if (pile === "todo") {
    const days = daysSince(item.updated_at);
    const waited =
      days === null
        ? "Waiting"
        : days === 0
          ? "Arrived today"
          : `Waiting ${days} ${days === 1 ? "day" : "days"}`;
    return { text: waited, detail: day && days !== 0 ? `since ${day}` : "", tone: "plain" };
  }
  return { text: item.stage_label, detail: day, tone: "plain" };
}

/* A CGPA as a transcript prints it. */
export function cgpaText(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(2) : "";
}

/* What each pile is called on the desk it is shown on. */
export const PILE_LABEL: Record<WorklistView, string> = {
  todo: "To decide",
  hold: "On hold",
  done: "Done",
  all: "All",
};
