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
 * The list is the page, the whole width of it (10 November 2026): the Committee
 * already works from a list in UMS, and a list beside an empty pane was a third
 * of the screen doing the work of all of it. A nomination opens over the list (3
 * December 2026) as a tall column in the middle of the screen: the few facts a
 * reviewer needs first, a row for everything else that opens a card beside the
 * column - the student on the left, the pages on the right, stacked as far as a
 * side has room and moved by the reviewer as they like (5 December 2026) - the
 * step to the next one at its head and the moves this desk may make at its foot
 * (Desk.tsx, DeskSummary.tsx, deskLayout.ts). Closing it leaves the reviewer on the list as it was left. A
 * decision moves on to the next nomination that waits, so a desk works down its
 * list without returning to it. The column replaced a page of every panel side
 * by side under a bar of moves, which showed all of it at once.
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
import { Checks } from "./Checks";
import { Readings } from "./Readings";
import { changed, useLatest, usePoll } from "../usePoll";
import { useMediaQuery } from "../useMediaQuery";
import { IdentityPanel } from "./Identity";
import { RecordMatchPanel } from "../components/RecordMatch";
import { History, PassedBy } from "./Shared";
import { JourneyStepper } from "../components/JourneyStepper";
import { HodProfileEditor } from "./HodProfile";
import { AnalyticsPortal } from "./Analytics";
import { Decision } from "./Decision";
import { DeskDialog } from "./Desk";
import type { CardSpec, OpenCard } from "./Desk";
import { DeskSummary } from "./DeskSummary";
import { captureFor, doneCount, pageOf, sideFor, sideOf } from "./deskKit";
import type { PanelKey, Side, Travel } from "./deskKit";
import type { Placed } from "./deskLayout";
import { movesFor } from "./decisionKit";
import type { ReviewRole } from "./decisionKit";
import { Worklist } from "./Worklist";
import { arrange, countPiles, matches, pileOf } from "./worklistKit";
import type { WorklistView } from "./worklistKit";
import { documentTypeLabel, spokenCategory } from "../plain";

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

/* The box a decision is confirmed in, open on the move that was pressed. */
type Deciding = WorkflowAction | null;

/* How long the line saying what the last move did stays up: long enough to read
   the longest of them, a hold with its deadline, at an unhurried pace. */
const OUTCOME_SHOWN_MS = 12_000;

/* The open cards, each with its side, in the order each side stacks them. */
type Cards = Placed[];
const NO_CARDS: Cards = [];
/* Until the desk has measured its sides, both are taken to have room. */
const ROOM_EVERYWHERE: Record<Side, boolean> = { left: true, right: true };

/* Where the cards go beside the column rather than over it, and where there is
   a side for them on each hand of it (Desk.css uses the same widths). */
const CARDS_BESIDE = "(min-width: 48rem)";
const CARDS_BOTH_SIDES = "(min-width: 75rem)";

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
  /* An open nomination is a column over the list with cards either side of it.
     The decision opens in a box from the column's foot; everything read off the
     pages, in a box from a page's card. */
  const [deciding, setDeciding] = useState<Deciding>(null);
  const [showingReadings, setShowingReadings] = useState(false);
  const [cards, setCards] = useState<Cards>(NO_CARDS);
  /* Whether each side has room under its cards for another (Desk.tsx says). */
  const [room, setRoom] = useState<Record<Side, boolean>>(ROOM_EVERYWHERE);
  /* Which way the column's contents arrive, so Next reads as moving on. */
  const [travel, setTravel] = useState<Travel>("open");
  /* The column on its way out: still drawn, with what it showed, until its exit
     has run (Desk.tsx). */
  const [closing, setClosing] = useState(false);
  const beside = useMediaQuery(CARDS_BESIDE);
  const bothSides = useMediaQuery(CARDS_BOTH_SIDES);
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
  const closingRef = useLatest(closing);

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
        if (reopen && showing && !closingRef.current) {
          const summary = body.nominations.find((item) => item.id === showing.id);
          if (summary && summary.updated_at !== showing.updated_at) {
            const fresh = await readNomination(showing.id);
            /* Not if it was closed, or another opened, while this was read. */
            if (openRef.current?.id === showing.id && !closingRef.current) setOpen(fresh);
          }
        }
        return body.nominations;
      } catch (cause) {
        setError(cause instanceof ApiError ? cause.message : "Could not load your nominations.");
        return null;
      }
    },
    [openRef, closingRef],
  );

  usePoll(
    useCallback(async () => {
      await refresh();
    }, [refresh]),
  );

  async function openOne(id: string, keepOutcome = false, way: Travel = "open"): Promise<void> {
    if (!keepOutcome) setOutcome(null);
    setDeciding(null);
    setShowingReadings(false);
    try {
      const found = await readNomination(id);
      /* A new nomination starts with both sides clear: a card about the last
         student must not sit beside the next one. */
      setCards(NO_CARDS);
      setTravel(way);
      setClosing(false);
      setOpen(found);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not open that.");
    }
  }

  /* Back to the list. The column plays its way out first, and closed() takes it
     off the page; what the last move did may stay said over the list. */
  function closeOpen(keepOutcome = false): void {
    if (!open || closing) return;
    if (!keepOutcome) setOutcome(null);
    setDeciding(null);
    setShowingReadings(false);
    setClosing(true);
  }

  function closed(): void {
    setOpen(null);
    setClosing(false);
    setCards(NO_CARDS);
    setWalk([]);
  }

  /* Where a row's card opens: under the cards already on its side while there is
     room, else on the other side if that has room (5 December 2026, the ask:
     "dynamically spacing use krega"). A medium screen has one side, beside the
     column, and every card joins whichever side is already open. */
  function whereNext(key: PanelKey): Side {
    if (!bothSides) return cards[0]?.side ?? sideOf(key);
    const holding = {
      left: cards.filter((item) => item.side === "left").length,
      right: cards.filter((item) => item.side === "right").length,
    };
    return sideFor(key, room, holding);
  }

  /* A row of the column opens its card, or closes it if it is already open. A
     phone shows one card at a time, as a sheet. */
  function openCard(key: PanelKey): void {
    if (cards.some((item) => item.key === key)) {
      closeCard(key);
      return;
    }
    const card: Placed = { key, side: whereNext(key) };
    setCards((prior) => (beside ? [...prior.filter((item) => item.key !== key), card] : [card]));
  }

  function closeCard(key: PanelKey): void {
    setCards((prior) => prior.filter((item) => item.key !== key));
  }

  /* The window narrowed. To one side: every card goes to the side the pages are
     on, if any are, in the order they were in. To a phone: the newest card stays,
     as a sheet. */
  if (!beside && cards.length > 1) {
    setCards(cards.slice(-1));
  } else if (beside && !bothSides && new Set(cards.map((item) => item.side)).size > 1) {
    const side: Side = cards.some((item) => item.side === "right") ? "right" : "left";
    setCards(cards.map((item) => ({ ...item, side })));
  }

  /* The browser's Back, a mouse's back button among them, does what "All
     nominations" does. Stepping to the next nomination is not a step deeper, so
     Back from any of them returns to the list. Back from another tab returns to
     the queue. */
  useBackStep(open !== null && !closing, () => closeOpen());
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
    void openOne(id, false, "open");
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
      closeOpen(true);
      return;
    }
    setOutcome(`${message} The next one is open - ${waiting.size} left to decide.`);
    if (!walk.includes(next)) setWalk((prior) => [...prior, next]);
    await openOne(next, true, "next");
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
  const cgpa = statedFigure(payload, "CGPA");
  const attendance = statedFigure(payload, "Attendance");
  /* The Head of Department holding it keeps it or sends it on to one who covers
     its subject (the supervising faculty, 5 October 2026). */
  const canSend =
    role === "committee" &&
    open?.stage === "committee_review" &&
    open.routing?.assigned_to === subjectId;

  /* What each card holds - the panels the one page used to show side by side,
     each now one press from the column. */
  function cardFor(key: PanelKey | null): CardSpec | null {
    if (!open || !key) return null;
    const readings = payload?.evidence ?? [];
    const page = pageOf(key);
    if (page !== null) {
      const index = readings.findIndex((item) => item.document_id === page);
      const reading = index >= 0 ? readings[index] : undefined;
      const capture = reading ? captureFor(reading, open.issuer_captures ?? []) : undefined;
      const earlier = open.prior_claims?.documents?.filter(
        (item) => item.document_id === page && item.has_prior_use,
      );
      return {
        key,
        title: documentTypeLabel(reading?.document_type),
        subtitle: [
          reading?.verification?.issuer,
          readings.length > 1 ? `Document ${index + 1} of ${readings.length}` : "",
        ]
          .filter(Boolean)
          .join(" · "),
        body: (
          <>
            {/* What must not wait to be found on this page, first. */}
            {reading && <DocumentAlerts readings={[reading]} showPage={false} />}
            <EvidenceViewer
              key={`${open.id}:${page}`}
              nominationId={open.id}
              readings={readings}
              studentIdentity={open.identity}
              onWhatWasRead={() => setShowingReadings(true)}
              focusId={page}
            />
            {/* What the issuer's own page showed when this system opened it - or,
                for an admit card, the codes it prints - beside the page itself. */}
            {reading && (
              <IssuerPages captures={capture ? [capture] : []} readings={[reading]} />
            )}
            {reading && <NotCheckedPanel readings={[reading]} given={payload?.not_checked} />}
            {earlier && earlier.length > 0 && (
              <PriorClaims
                claims={{ documents: earlier, note: open.prior_claims?.note ?? "" }}
                readings={readings}
              />
            )}
          </>
        ),
      };
    }
    switch (key) {
      case "student":
        return {
          key,
          title: "Name and record",
          subtitle: open.identity?.is_supplied ? open.identity.display_name : undefined,
          body: (
            <>
              <IdentityPanel
                identity={open.identity}
                cgpa={cgpa}
                attendance={attendance}
                photo={payload?.evidence?.find((e) => e.visual_assets?.candidate_photo)?.visual_assets?.candidate_photo}
                recordMatch={open.record_match}
              />
              {/* Nothing to compare when the student gave no name or number: the
                  panel above already says what to do. */}
              {open.identity?.is_supplied && <RecordMatchPanel match={open.record_match} />}
            </>
          ),
        };
      case "checks": {
        const points = open.verification_points ?? [];
        const done = doneCount(points, open.checks ?? {});
        return {
          key,
          title: "To verify",
          subtitle: points.length > 0 ? `${done} of ${points.length} checked` : undefined,
          body: (
            <Checks
              nominationId={open.id}
              points={points}
              checks={open.checks ?? {}}
              editable={open.available_actions.length > 0}
              role={role}
              onChanged={(checks) =>
                setOpen((prior) => (prior && prior.id === open.id ? { ...prior, checks } : prior))
              }
              inDialog
            />
          ),
        };
      }
      case "words":
        /* The student's own words about the claim, then their note. The
           description was never saved before 8 October 2026, so an older
           nomination shows the note alone. */
        return {
          key,
          title: "Student's note",
          body: (
            <>
              <ClaimDescription text={payload?.description} />
              <StudentNote note={payload?.note} />
            </>
          ),
        };
      case "history":
        return {
          key,
          title: "History",
          subtitle: open.title,
          body: (
            <>
              <JourneyStepper stage={open.stage} stageLabel={open.stage_label} history={open.history} />
              <History entries={open.history} />
            </>
          ),
        };
      case "committee":
        return {
          key,
          title: "From the Committee",
          body: (
            <>
              {/* What the Committee granted on passing it on: the Incharge acts on
                  this line, and the decision sheet carries it. */}
              {open.granted && (
                <p className="desk-grant">
                  🎓 Granted: <b>{open.granted.text}</b>
                </p>
              )}
              {open.passed_by && <PassedBy pass={open.passed_by} />}
            </>
          ),
        };
      case "packet":
        return {
          key,
          title: "Checklist",
          subtitle: "What the University asks for in this category",
          body: hasPacket ? (
            <>
              {/* No tick handler: the packet is read-only here. What the student
                  attached is theirs, and a reviewer's to confirm. */}
              <DocumentPacket
                packet={payload!.packet!}
                added={(payload?.evidence ?? [])
                  .filter((item) => item.attached_for === OTHER_DOCUMENT)
                  .map((item) => ({ label: item.student_label ?? "" }))}
              />
              {/* What is not a file, and so is not in the meter above. */}
              <RecordEvidence
                stated={payload!.packet!.stated_on_record}
                pending={payload!.packet!.pending}
              />
            </>
          ) : null,
        };
      case "pages":
        return {
          key,
          title: "Documents",
          body: (
            <EvidenceViewer
              key={open.id}
              nominationId={open.id}
              readings={readings}
              studentIdentity={open.identity}
              onWhatWasRead={() => setShowingReadings(true)}
            />
          ),
        };
      case "send":
        return {
          key,
          title: "Send to another Head of Department",
          subtitle: "Sending moves who reads it. Nothing is decided by it.",
          body: <SendOn key={open.id} nominationId={open.id} onSent={moved} />,
        };
      default:
        return null;
    }
  }

  const showTabs = role === "committee" && isHod;

  const toast = outcome ? (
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
  ) : null;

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
      {error && !open && <p className="notice notice--gap">{error}</p>}
      {/* What the last move did, said over the page rather than in it: a line that
          asks nothing of the reader must not push the list down. Over the foot
          of the column instead while one is open. */}
      {(!open || closing) && toast}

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

      {/* The nomination, over the list it was opened from: a column with the
          few facts that matter first, cards either side for the rest, and the
          moves this desk may make at its foot - each confirmed in a box of its
          own, so nothing is decided by a single press. */}
      {open && (
        <DeskDialog
          label={
            open.identity?.is_supplied
              ? `${open.identity.display_name}: ${open.title || spokenCategory(open.category)}`
              : open.title || spokenCategory(open.category)
          }
          leaving={closing}
          cards={cards.flatMap((item): OpenCard[] => {
            const spec = cardFor(item.key);
            return spec ? [{ ...item, spec }] : [];
          })}
          inline={beside}
          both={bothSides}
          travel={travel}
          onCloseCard={closeCard}
          onCloseCards={() => setCards(NO_CARDS)}
          onArrange={setCards}
          onRoom={setRoom}
          onDismiss={() => closeOpen()}
          onLeft={closed}
        >
          <DeskSummary
            open={open}
            role={role}
            cgpa={cgpa}
            attendance={attendance}
            canSend={canSend}
            placed={new Map(cards.map((item) => [item.key, item.side]))}
            whereNext={whereNext}
            inline={beside}
            travel={travel}
            onPanel={openCard}
            place={
              at >= 0 && walk.length > 1
                ? { at: at + 1, of: walk.length, previous: previous !== null, next: following !== null }
                : null
            }
            onStep={(way) => {
              const target = way === "previous" ? previous : following;
              if (target) void openOne(target, false, way);
            }}
            onClose={() => closeOpen()}
            moves={moves}
            onMove={(action) => setDeciding(action)}
            problem={error}
            outcome={closing ? null : toast}
          />
        </DeskDialog>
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

      {/* The decision, in a box of its own, already on the move that was pressed:
          say what it needs, confirm. Opened from the column's foot, so the pages
          stay one click away and nothing is decided by scrolling past it. */}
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
            initialMove={deciding}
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
