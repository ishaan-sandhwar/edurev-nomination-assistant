/* The reviewer portal — one component for the Standing Committee and the
 * Category Incharge.
 *
 * They are the same screen because the difference between them is authorization,
 * not layout, and the server already expresses it. Every nomination arrives with
 * `available_actions` for the calling role, and the buttons are drawn from that
 * list. So the interface cannot offer a move the API would refuse, and the rule
 * "only the Committee passes work to the Category Incharge" is stated in exactly
 * one place — the transition table — rather than restated here where it could
 * drift.
 *
 * The list itself is the server's answer too. A nomination the Committee
 * returned is not in an Incharge list because the query does not select it, and
 * neither is one in another Incharge category — not because this component
 * filters either out afterwards.
 *
 * Two states of one page (10 November 2026). With nothing open it is the list,
 * the whole width of it: the Committee already works from a list in UMS, and a
 * list beside an empty pane was a third of the screen doing the work of all of
 * it. With a nomination open it is that nomination, under a bar that holds the
 * way back, the step to the next one and the moves this desk may make. A
 * decision moves on to the next nomination that waits, so a desk works down its
 * list without returning to it.
 *
 * The Incharge desk is the last one, so it is the desk that has somewhere to send
 * the result: Examination updates a grade, Attendance applies a bonus, and
 * neither reads this portal. Hence the decision sheet, which is a record of what
 * people already decided rather than a decision of its own.
 *
 * Nothing here decides anything on its own. Returning demands a reason, because a
 * student who is told "returned" and nothing else has been given no way forward,
 * and design rules §2 rule 7 asks for remediation rather than discouragement.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { useBackStep } from "../backSteps";
import { Overlay } from "../components/Overlay";
import { CategoryFilter } from "../components/CategoryFilter";
import type { CategoryCount } from "../components/CategoryFilter";
import { DocumentAlerts } from "../components/DocumentAlerts";
import { SendOn } from "../components/SendOn";
import { InfoButton } from "../components/InfoButton";
import { EvidenceViewer } from "../components/EvidenceViewer";
import { IssuerPages } from "../components/IssuerPages";
import { NotCheckedPanel } from "../components/NotCheckedPanel";
import { PriorClaims } from "../components/PriorClaims";
import {
  ApiError,
  downloadDecisions,
  listNominations,
  ownProfileApi,
  readNomination,
} from "../api/client";
import type {
  NominationDetail,
  NominationSummary,
  PrepareResponse,
  WorkflowAction,
} from "../api/types";
import { DocumentPacket, RecordEvidence } from "../components/Panels";
import { OTHER_DOCUMENT } from "../extraDocument";
import { ClaimDescription, StudentNote } from "../components/StudentNote";
import { ChecksButton } from "./Checks";
import { Readings } from "./Readings";
import { changed, useLatest, usePoll } from "../usePoll";
import { IdentityPanel } from "./Identity";
import { RecordMatchPanel } from "../components/RecordMatch";
import { History, PassedBy, StageBadge } from "./Shared";
import { JourneyStepper } from "../components/JourneyStepper";
import { HodProfileEditor } from "./HodProfile";
import { AnalyticsPortal } from "./Analytics";
import { Decision } from "./Decision";
import { MOVE_LABEL, movesFor } from "./decisionKit";
import type { ReviewRole } from "./decisionKit";
import { Worklist } from "./Worklist";
import { arrange, countPiles, matches, pileOf, timeLeft } from "./worklistKit";
import type { WorklistView } from "./worklistKit";
import { spokenCategory } from "../plain";

/* The categories a Committee member chose to work through first, kept for this
   browser tab only: a reload keeps them, a new tab or a new day starts on the
   whole queue. Keyed by who is signed in, so the next person at the same tab
   does not inherit them. Only category names are kept - nothing about anybody. */
const CHOSEN_KEY = "edurev.queue-categories";
const CATEGORY_NAME = /^[a-z0-9_]{1,64}$/;

function storedCategories(subjectId: string): string[] {
  try {
    const raw = window.sessionStorage.getItem(`${CHOSEN_KEY}:${subjectId}`);
    const kept: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(kept)
      ? kept.filter((item): item is string => typeof item === "string" && CATEGORY_NAME.test(item))
      : [];
  } catch {
    /* Site data blocked or the value unreadable: the whole queue. */
    return [];
  }
}

function storeCategories(subjectId: string, categories: string[]): void {
  try {
    window.sessionStorage.setItem(`${CHOSEN_KEY}:${subjectId}`, JSON.stringify(categories));
  } catch {
    /* Not kept across a reload; the filter still works on this page. */
  }
}

/* How the bar draws each move: the one that moves it on is the screen's one
   primary action, the one that ends it is marked as that, the rest are plain. */
const MOVE_CLASS: Partial<Record<WorkflowAction, string>> = {
  approve: "button--primary",
  reject: "button--reject",
};

/* The box a decision is confirmed in is open on one move, or open to choose one
   (a phone, where the bar has room for a single button). */
type Deciding = WorkflowAction | "choose" | null;

/* How long the line saying what the last move did stays up: long enough to read
   the longest of them, a hold with its deadline, at an unhurried pace. */
const OUTCOME_SHOWN_MS = 12_000;

/* The ledger has already turned the profile into "observed" strings carrying
   their units. Reading them back beats recomputing a number a second way and
   risking the two disagreeing on the same screen. */
function statedFigure(
  payload: Partial<PrepareResponse> | undefined,
  needle: string,
): string | undefined {
  const rows = payload?.eligibility ?? [];
  for (const row of rows) {
    for (const requirement of row.requirements ?? []) {
      const observed = requirement.observed?.trim();
      /* The ledger writes an em-dash where a criterion does not apply. Showing
         that as a fact would be noise: a row saying "Attendance —" tells a
         reviewer nothing, so the row is left out instead. */
      if (requirement.description.includes(needle) && observed && observed !== "—") {
        return observed;
      }
    }
  }
  return undefined;
}

export function ReviewPortal({
  role,
  isHod = false,
  subjectId = "",
}: {
  role: ReviewRole;
  isHod?: boolean;
  /* Who is signed in, so the one holding a nomination is offered "Send to". */
  subjectId?: string;
}) {
  /* A Head of Department keeps a routing profile beside their queue; nobody else
     on the Committee is routed to, so nobody else sees the tab. */
  const [tab, setTab] = useState<"queue" | "analytics" | "profile">("queue");
  const [queue, setQueue] = useState<NominationSummary[]>([]);
  /* False until the first list arrives: an empty desk is not announced while the
     list is still on its way. */
  const [loaded, setLoaded] = useState(false);
  const [note, setNote] = useState("");
  const [open, setOpen] = useState<NominationDetail | null>(null);
  const [sheetPending, setSheetPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<string | null>(null);
  /* An open nomination is one page: what to verify, the note and the documents,
     beside the pages to verify them against (6 October 2026, for both desks). What
     was read, the history and the decision each open in a box from the bar. */
  const [deciding, setDeciding] = useState<Deciding>(null);
  const [showingHistory, setShowingHistory] = useState(false);
  const [showingReadings, setShowingReadings] = useState(false);
  /* Which pile the list shows and what is typed in its search. Kept here, not in
     the list, so both are as they were left when a nomination is closed. */
  const [view, setView] = useState<WorklistView>("todo");
  const [query, setQuery] = useState("");
  /* The rows being worked through, in the order the list showed them when one was
     opened. Previous and Next walk it, and a decision moves on along it - so the
     order under a reviewer's hand does not change as rows leave the pile. */
  const [walk, setWalk] = useState<string[]>([]);
  /* The categories this Committee member is working through, if they narrowed
     the queue to some (his ask, 15 October 2026: RPL first, or RPL and Grade
     Upgradation together). An Incharge holds one category, so has nothing to
     narrow. */
  const [chosen, setChosen] = useState<string[]>(() =>
    role === "committee" ? storedCategories(subjectId) : [],
  );

  function choose(next: string[]): void {
    setChosen(next);
    storeCategories(subjectId, next);
  }

  /* What the last move did is said once and then leaves the screen on its own. */
  useEffect(() => {
    if (!outcome) return;
    const timer = window.setTimeout(() => setOutcome(null), OUTCOME_SHOWN_MS);
    return () => window.clearTimeout(timer);
  }, [outcome]);

  /* Read inside the poll without making the poll depend on it - see the same
     note in StudentPortal. */
  const openRef = useLatest(open);

  /* The list as the server has it now. `reopen` false is for the moment after a
     decision, when what is open is about to be replaced by the next one. */
  const refresh = useCallback(
    async (reopen = true): Promise<NominationSummary[] | null> => {
      try {
        const body = await listNominations();
        /* Commit only a real change. A poll that finds the same queue must not
           re-render it, or the list moves under the cursor of whoever is reading.
           A hold's deadline passing moves nothing on the server and still moves
           the row to this desk's pile, so it counts. */
        setQueue((prior) =>
          changed(
            prior,
            body.nominations,
            (item) => `${item.id}:${item.stage}:${item.updated_at}:${item.hold?.ended ? 1 : 0}`,
          )
            ? body.nominations
            : prior,
        );
        setNote(body.queue_note);
        setLoaded(true);
        setError(null);

        // A reviewer can be looking at a nomination someone else has just moved.
        // Refreshing it also refreshes `available_actions`, so the buttons stop
        // offering a decision that is no longer theirs to make.
        const showing = openRef.current;
        if (reopen && showing) {
          const summary = body.nominations.find((item) => item.id === showing.id);
          if (summary && summary.updated_at !== showing.updated_at) {
            setOpen(await readNomination(showing.id));
          }
        }
        return body.nominations;
      } catch (cause) {
        setError(cause instanceof ApiError ? cause.message : "Could not load your nominations.");
        return null;
      }
    },
    [openRef],
  );

  usePoll(
    useCallback(async () => {
      await refresh();
    }, [refresh]),
  );

  async function openOne(id: string, keepOutcome = false): Promise<void> {
    if (!keepOutcome) setOutcome(null);
    setDeciding(null);
    setShowingHistory(false);
    setShowingReadings(false);
    try {
      setOpen(await readNomination(id));
      /* The list may have been scrolled; an opened nomination starts at its top. */
      window.scrollTo({ top: 0 });
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not open that.");
    }
  }

  function closeOpen(): void {
    setOpen(null);
    setOutcome(null);
    setDeciding(null);
  }

  /* The browser's Back, a mouse's back button among them, does what "All
     nominations" does. Stepping to the next nomination is not a step deeper, so
     Back from any of them returns to the list. Back from another tab returns to
     the queue. */
  useBackStep(open !== null, closeOpen);
  useBackStep(tab !== "queue", () => setTab("queue"));

  /* A hold still inside its deadline is waiting for the student, not for this
     desk; once the deadline passes it is this desk's to decide again
     (worklistKit, pileOf). */
  const waitingCount = queue.filter((item) => pileOf(item) === "todo").length;
  /* Each category in the queue with how many of its rows it holds, in a fixed
     order so a poll that changes a count never moves a tick under the cursor. A
     chosen category stays listed at nought, so it can still be unticked. */
  const categoryCounts = useMemo<CategoryCount[]>(() => {
    const counts = new Map<string, number>(chosen.map((category) => [category, 0]));
    for (const item of queue) counts.set(item.category, (counts.get(item.category) ?? 0) + 1);
    return [...counts]
      .map(([category, count]) => ({ category, count }))
      .sort((first, second) =>
        spokenCategory(first.category).localeCompare(spokenCategory(second.category)),
      );
  }, [queue, chosen]);
  const narrowed = role === "committee" && chosen.length > 0;
  /* What this desk is looking at: everything, or the categories it picked. The
     tab above keeps counting the whole queue. */
  const desk = useMemo(
    () => (narrowed ? queue.filter((item) => chosen.includes(item.category)) : queue),
    [queue, narrowed, chosen],
  );
  const counts = useMemo(() => countPiles(desk), [desk]);
  /* The rows the list draws: one pile in the order it is worked, then the search. */
  const rows = useMemo(
    () => arrange(desk, view).filter((item) => matches(item, query)),
    [desk, view, query],
  );
  /* A row names its category only when the list holds more than one: never on
     an Incharge's list, nor once the Committee has narrowed to one. */
  const mixedCategories = new Set(rows.map((item) => item.category)).size > 1;
  /* What this Incharge has already settled, which is what the sheet carries. The
     count is taken from the queue rather than fetched, so the button says the
     same number the list shows. */
  const settled = queue.filter(
    (item) => item.stage === "accepted" || item.stage === "rejected",
  );

  function openFromList(id: string): void {
    setWalk(rows.map((item) => item.id));
    void openOne(id);
  }

  /* Where the open nomination is along the rows being worked through, and the
     nearest one each way that this desk can still see. */
  const at = open ? walk.indexOf(open.id) : -1;
  function neighbour(by: 1 | -1): string | null {
    const visible = new Set(queue.map((item) => item.id));
    for (let index = at + by; at >= 0 && index >= 0 && index < walk.length; index += by) {
      if (visible.has(walk[index])) return walk[index];
    }
    return null;
  }
  const previous = neighbour(-1);
  const following = neighbour(1);

  /* After a decision: the next nomination that waits for this desk, along the
     rows being worked through - the ones after this one first, then any passed
     over, then anything that arrived since. With none left, back to the list. */
  async function moved(message: string): Promise<void> {
    if (!open) return;
    const decided = open.id;
    setError(null);
    const list = (await refresh(false)) ?? queue;
    const waiting = new Set(
      (narrowed ? list.filter((item) => chosen.includes(item.category)) : list)
        .filter((item) => pileOf(item) === "todo" && item.id !== decided)
        .map((item) => item.id),
    );
    const here = walk.indexOf(decided);
    const next =
      walk.slice(here + 1).find((id) => waiting.has(id)) ??
      walk.slice(0, Math.max(here, 0)).find((id) => waiting.has(id)) ??
      arrange(list, "todo").find((item) => waiting.has(item.id))?.id;

    if (!next) {
      setOutcome(`${message} Nothing else is waiting for you.`);
      setOpen(null);
      setWalk([]);
      return;
    }
    setOutcome(`${message} The next one is open - ${waiting.size} left to decide.`);
    if (!walk.includes(next)) setWalk((prior) => [...prior, next]);
    await openOne(next, true);
  }

  async function takeSheet(): Promise<void> {
    setSheetPending(true);
    setError(null);
    try {
      const sheet = await downloadDecisions();
      /* A blob URL is handed to a temporary anchor because the route needs the
         session header and a plain link sends none. Revoked immediately after:
         the browser has already taken the bytes by then, and leaving the URL
         alive leaves named student data reachable from this tab. */
      const anchor = document.createElement("a");
      anchor.href = sheet.url;
      anchor.download = sheet.filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(sheet.url);
      setOutcome(
        sheet.count === 0
          ? "Nothing is settled in this category yet, so the sheet is empty apart from its headings."
          : `${sheet.count} settled ${sheet.count === 1 ? "nomination" : "nominations"} downloaded as ${sheet.filename}.`,
      );
    } catch (cause) {
      setError(
        cause instanceof ApiError ? cause.message : "Could not build the decision sheet.",
      );
    } finally {
      setSheetPending(false);
    }
  }

  /* A stored payload is whatever was saved with the nomination, so each panel is
     checked for the shape it actually reads rather than for the key existing. An
     empty object is truthy, and DocumentPacket reads `.supplied.length`. */
  const payload = open?.payload as Partial<PrepareResponse> | undefined;
  const hasPacket = Array.isArray(payload?.packet?.supplied);
  const moves = open ? movesFor(open.available_actions, role) : [];
  /* How long an open hold still has, counted in days as the list counts it. */
  const held = open?.hold && !open.hold.ended ? timeLeft(open.hold.until) : "";

  const showTabs = role === "committee" && isHod;

  return (
    <div className="portal">
      {showTabs && (
        <nav className="tabs" aria-label="Sections">
          <button
            className={`tab ${tab === "queue" ? "tab--on" : ""}`}
            onClick={() => setTab("queue")}
            type="button"
          >
            Queue {waitingCount > 0 && <span className="tab__count">{waitingCount}</span>}
          </button>
          <button
            className={`tab ${tab === "analytics" ? "tab--on" : ""}`}
            onClick={() => setTab("analytics")}
            type="button"
          >
            Analytics
          </button>
          <button
            className={`tab ${tab === "profile" ? "tab--on" : ""}`}
            onClick={() => setTab("profile")}
            type="button"
          >
            My routing profile
          </button>
        </nav>
      )}

      {showTabs && tab === "analytics" ? (
        <AnalyticsPortal embedded />
      ) : showTabs && tab === "profile" ? (
        <HodProfileEditor api={ownProfileApi} />
      ) : (
      <>
      {/* Over an open nomination, and staying there as it scrolls: the way back,
          the step to the next one, and every move this desk may make - each a
          press away from wherever the reading stopped. */}
      {open && (
        <div className={`deskbar ${showTabs ? "deskbar--tabbed" : ""}`}>
          <div className="deskbar__nav">
            <button className="deskbar__back" type="button" onClick={closeOpen}>
              <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
                <path
                  d="M12.5 4.5L7 10l5.5 5.5"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              {/* One of the two is drawn: the short one where the bar has a
                  phone's width to share with the moves. */}
              <span className="deskbar__back-long">All nominations</span>
              <span className="deskbar__back-short">List</span>
            </button>
            {at >= 0 && walk.length > 1 && (
              <div className="deskbar__step" role="group" aria-label="Move between nominations">
                <button
                  className="deskbar__arrow"
                  type="button"
                  onClick={() => previous && void openOne(previous)}
                  disabled={!previous}
                  aria-label="Previous nomination"
                  title="Previous nomination"
                >
                  <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
                    <path
                      d="M12 5l-5 5 5 5"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.8"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>
                <span className="deskbar__place">
                  {at + 1} of {walk.length}
                </span>
                <button
                  className="deskbar__arrow"
                  type="button"
                  onClick={() => following && void openOne(following)}
                  disabled={!following}
                  aria-label="Next nomination"
                  title="Next nomination"
                >
                  <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
                    <path
                      d="M8 5l5 5-5 5"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.8"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>
              </div>
            )}
          </div>

          <div className="deskbar__moves">
            <button
              className="button button--quiet"
              type="button"
              onClick={() => setShowingHistory(true)}
              aria-haspopup="dialog"
            >
              History
            </button>
            {moves.map((action) => (
              <button
                key={action}
                className={`button deskbar__move ${MOVE_CLASS[action] ?? ""}`}
                type="button"
                onClick={() => setDeciding(action)}
                aria-haspopup="dialog"
              >
                {MOVE_LABEL[action][role]}
              </button>
            ))}
            {/* A phone has room for one button; the moves are chosen in the box. */}
            {moves.length > 0 && (
              <button
                className="button button--primary deskbar__decide"
                type="button"
                onClick={() => setDeciding("choose")}
                aria-haspopup="dialog"
              >
                Decide
              </button>
            )}
          </div>
        </div>
      )}

      {error && <p className="notice notice--gap">{error}</p>}
      {/* What the last move did, said over the page rather than in it: a line that
          asks nothing of the reader must not push the next nomination down. */}
      {outcome && (
        <div className="desk-toast" role="status">
          <span>{outcome}</span>
          <button
            className="desk-toast__close"
            type="button"
            onClick={() => setOutcome(null)}
            aria-label="Dismiss"
          >
            <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
              <path d="M5 5l10 10M15 5L5 15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
          </button>
        </div>
      )}

      {!open && (
        <Worklist
          role={role}
          rows={rows}
          counts={counts}
          loaded={loaded}
          view={view}
          onView={setView}
          query={query}
          onQuery={setQuery}
          mixedCategories={mixedCategories}
          about={note}
          narrowed={narrowed}
          onShowEveryCategory={() => choose([])}
          onOpen={openFromList}
          filter={
            role === "committee" && (queue.length > 0 || chosen.length > 0) ? (
              <CategoryFilter counts={categoryCounts} chosen={chosen} onChange={choose} />
            ) : undefined
          }
          /* Only the last desk has anywhere to send a result. The Examination
             department updates a grade and the Attendance department applies a
             bonus; neither reads this portal, so the Incharge is the one who
             needs the decisions as a file. Nothing here decides anything - it
             writes down what people already decided (design rules §2, rule 1). */
          tools={
            role === "incharge" ? (
              <span className="worklist__sheet">
                <button
                  className="button"
                  type="button"
                  onClick={takeSheet}
                  disabled={sheetPending}
                >
                  {sheetPending ? "Building…" : `Download decisions (${settled.length})`}
                </button>
                <InfoButton
                  title="Download decisions"
                  text="Every accepted and rejected nomination in this category, as an Excel file for the Examination and Attendance departments. Returned work is not in it: it is back with the student and is not a decision."
                />
              </span>
            ) : undefined
          }
        />
      )}

      {open && (
        <div className="review__work">
          <section className="panel review__head">
            <div className="review__heading">
              <h2 className="review__name">
                {open.identity?.is_supplied ? open.identity.display_name : open.title}
              </h2>
              {open.identity?.is_supplied && <p className="review__claim">{open.title}</p>}
              <p className="review__meta">
                <span>{open.identity?.registration_number || "Student"}</span>
                <span>{spokenCategory(open.category)}</span>
                <span>Reference {open.id}</span>
              </p>
              {/* What the Committee granted on passing it on: the Incharge acts on
                  this line, and the decision sheet carries it. */}
              {open.granted && (
                <p className="review__granted">
                  🎓 Granted by the Committee: <b>{open.granted.text}</b>
                </p>
              )}
            </div>
            <div className="review__actions">
              {/* A hold past its deadline no longer waits for the student, whatever
                  the stage is called: the badge says what the list row says. */}
              <StageBadge
                stage={open.stage}
                label={open.hold?.ended ? "On hold - deadline passed" : open.stage_label}
              />
            </div>

            {open.passed_by && <PassedBy pass={open.passed_by} />}

            {/* Why this reached this Head of Department: the domain and the words
                that placed it there, or that the student is theirs. A routing
                reason is about who reads first, never about the claim. */}
            {/* Not when it is simply with the student's own Head of Department:
                that says nothing they do not know (his ask, 5 October 2026). */}
            {role === "committee" &&
              open.routing?.reason &&
              open.routing.kind !== "own" &&
              open.routing.kind !== "admin" && (
              <div className="route-why">
                <p className="route-why__line">
                  <strong>Why you:</strong> {open.routing.reason}
                </p>
                <InfoButton
                  title="Why this reached you"
                  label="Why this reached you"
                  text={[
                    open.routing.reason,
                    open.routing.statement
                      ? `It fits your own note: ${open.routing.statement.summary}`
                      : "",
                  ]
                    .filter(Boolean)
                    .join("\n")}
                />
              </div>
            )}

            {/* `reason` is the note on the latest move, whatever the move was -
                an approval note included, which the strip above already shows.
                So it is labelled by the stage it left the nomination in. */}
            {open.reason && (open.stage === "returned" || open.stage === "rejected") && (
              <p className="notice notice--unknown">
                <strong>{open.stage === "returned" ? "Returned for:" : "Rejected because:"}</strong>{" "}
                {open.reason}
              </p>
            )}

            {/* A hold keeps the nomination here while the student adds what was
                asked. Past the deadline nothing moves on its own: the decision
                comes back to this desk. */}
            {open.stage === "on_hold" && open.hold && (
              <div className={`notice ${open.hold.ended ? "notice--gap" : "notice--unknown"}`}>
                <strong>
                  {open.hold.ended
                    ? `The deadline passed on ${open.hold.until_label}. It is yours to decide again.`
                    : `On hold until ${open.hold.until_label}${held ? ` (${held})` : ""}.`}
                </strong>
                <p className="fineprint">Asked for: {open.hold.asked}</p>
              </div>
            )}

            {/* What must not wait to be found - a file whose own label says an
                AI tool made it, a blank picture - at the top of the page. */}
            <DocumentAlerts readings={payload?.evidence ?? []} />

            {/* The Head of Department holding it keeps it or sends it on to one who
                covers its subject (the supervising faculty, 5 October 2026). */}
            {role === "committee" &&
              open.stage === "committee_review" &&
              open.routing?.assigned_to === subjectId && (
                <SendOn key={open.id} nominationId={open.id} onSent={moved} />
              )}
          </section>

          {/* One page (6 October 2026): what to verify and the student's note on
              the left; who they are, the pages to verify it against and the
              packet on the right. Scrolling between a figure and its source is
              the friction this screen exists to remove, so they sit side by side. */}
          <div className="grid">
            <div className="stack">
              <ChecksButton
                nominationId={open.id}
                points={open.verification_points ?? []}
                checks={open.checks ?? {}}
                editable={open.available_actions.length > 0}
                role={role}
                onChanged={(checks) => setOpen({ ...open, checks })}
              />
              {/* Documents the issuer's site could check and nobody did, with
                  what the student said about each - right under the worklist,
                  because the issuer link beside each is the next click. */}
              <NotCheckedPanel
                readings={payload?.evidence ?? []}
                given={payload?.not_checked}
              />
              {/* The student's own words about the claim, then their note. The
                  description was never saved before 8 October 2026, so an older
                  nomination shows the note alone. */}
              <ClaimDescription text={payload?.description} />
              <StudentNote note={payload?.note} />
            </div>
            <div className="stack">
              {/* Who the student is, right above their documents (his ask,
                  6 October 2026): the face, name and number to hold the pages
                  against. */}
              <IdentityPanel
                identity={open.identity}
                cgpa={statedFigure(payload, "CGPA")}
                attendance={statedFigure(payload, "Attendance")}
                photo={payload?.evidence?.find((e) => e.visual_assets?.candidate_photo)?.visual_assets?.candidate_photo}
                recordMatch={open.record_match}
              />
              {/* Directly under the stated figures, because it is the answer
                  to the question that panel raises: the student stated these,
                  and this is how they compare to the record. */}
              {/* Nothing to compare when the student gave no name or number:
                  the panel above already says what to do. */}
              {open.identity?.is_supplied && <RecordMatchPanel match={open.record_match} />}
              {/* Keyed on the nomination so switching records remounts the
                  viewer rather than leaving the previous certificate on
                  screen while the next one loads. */}
              <EvidenceViewer
                key={open.id}
                nominationId={open.id}
                readings={payload?.evidence ?? []}
                studentIdentity={open.identity}
                onWhatWasRead={() => setShowingReadings(true)}
              />
              {/* No tick handler: the packet is read-only here. What the
                  student attached is theirs, and a reviewer's to confirm. */}
              {hasPacket && (
                <DocumentPacket
                  packet={payload!.packet!}
                  added={(payload?.evidence ?? [])
                    .filter((item) => item.attached_for === OTHER_DOCUMENT)
                    .map((item) => ({ label: item.student_label ?? "" }))}
                />
              )}
              {/* What is not a file, and so is not in the meter above. */}
              {hasPacket && (
                <RecordEvidence
                  stated={payload!.packet!.stated_on_record}
                  pending={payload!.packet!.pending}
                />
              )}
              {!hasPacket && (
                <section className="panel">
                  <p className="readout__empty">
                    This nomination was saved without a prepared evaluation. The
                    decision is still yours to make; there is simply nothing for
                    the system to show you about it.
                  </p>
                </section>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Everything read off the pages, what each issuer's own page showed and
          whether a page already backs another nomination - in a box from the
          documents, because it is looked into, not worked through. */}
      {open && (
        <Overlay
          open={showingReadings}
          onClose={() => setShowingReadings(false)}
          size="xl"
          title="What was read"
          subtitle={open.title}
        >
          <div className="grid">
            <div className="stack">
              {/* The full extracted readings and issuer verification links. */}
              <Readings readings={payload?.evidence ?? []} />
            </div>
            <div className="stack">
              {/* What each issuer's own page showed when this system opened it,
                  from the server's copies, beside what was read. */}
              <IssuerPages
                key={`captures-${open.id}`}
                captures={open.issuer_captures ?? []}
                readings={payload?.evidence ?? []}
              />
              {/* A fact about the pages, not about this student: whether any of
                  them already carries a nomination. A record, never a rule - the
                  criteria do not say whether one achievement may back two benefits
                  (docs/data_gaps.md §7). */}
              <PriorClaims claims={open.prior_claims} readings={payload?.evidence ?? []} />
              {/* No "Whose documents these are" panel on any desk: the author found
                  it of no use (7 October 2026). Each page's card under Documents
                  still says whether its name is the one on the nomination. */}
            </div>
          </div>
        </Overlay>
      )}

      {/* Where it has been and who moved it, in a box from the bar - looked up
          now and then, so it no longer takes a tab. */}
      {open && (
        <Overlay
          open={showingHistory}
          onClose={() => setShowingHistory(false)}
          size="lg"
          title="History"
          subtitle={open.title}
        >
          <JourneyStepper stage={open.stage} stageLabel={open.stage_label} history={open.history} />
          <History entries={open.history} />
        </Overlay>
      )}

      {/* The decision, in a box of its own, already on the move that was pressed:
          say what it needs, confirm. Opened from the bar, so the pages stay one
          click away and nothing is decided by scrolling past it. */}
      {open && (
        <Overlay
          open={deciding !== null}
          onClose={() => setDeciding(null)}
          kind="drawer"
          size="md"
          title="Your decision"
          subtitle={
            open.identity?.is_supplied
              ? `${open.identity.display_name} · ${open.title}`
              : open.title
          }
        >
          <Decision
            key={`${open.id}:${open.stage}:${open.updated_at}:${deciding}`}
            open={open}
            role={role}
            initialMove={deciding === "choose" ? null : deciding}
            onMoved={async (message) => {
              setDeciding(null);
              await moved(message);
            }}
            onError={(message) => setError(message)}
          />
        </Overlay>
      )}
      </>
      )}
    </div>
  );
}
