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
 * The queue itself is the server's answer too. A nomination the Committee
 * returned is not in an Incharge list because the query does not select it, and
 * neither is one in another Incharge category — not because this component
 * filters either out afterwards.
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

import { useCallback, useState } from "react";
import { EvidenceViewer } from "../components/EvidenceViewer";
import { IssuerPages } from "../components/IssuerPages";
import { NameCheck } from "../components/NameCheck";
import { PriorClaims } from "../components/PriorClaims";
import {
  ApiError,
  actOnNomination,
  downloadDecisions,
  listNominations,
  ownProfileApi,
  readNomination,
} from "../api/client";
import type { NominationDetail, NominationSummary, PrepareResponse, Role } from "../api/types";
import { CourseMapping, DocumentPacket, RecordEvidence } from "../components/Panels";
import { StudentNote } from "../components/StudentNote";
import { Checks } from "./Checks";
import { Readings } from "./Readings";
import { changed, useLatest, usePoll } from "../usePoll";
import { IdentityPanel } from "./Identity";
import { RecordMatchPanel } from "../components/RecordMatch";
import { History, PassedBy, StageBadge, whenMoment } from "./Shared";
import { JourneyStepper } from "../components/JourneyStepper";
import { HodProfileEditor } from "./HodProfile";
import type { RoutingSummary } from "../api/types";
import { spokenCategory } from "../plain";

/* A queue row's one-line answer to "why is this mine": the student is theirs, or
   the claim is in a domain they cover. Nothing for a nomination in the pool. */
function routeLabel(routing: RoutingSummary | null | undefined): string | null {
  if (!routing || routing.state !== "assigned") return null;
  if (routing.own_hod) return routing.kind === "admin" ? "Your student · document" : "Your student";
  return routing.domain_label || null;
}

/* The roles that actually reach this screen. `admin` maintains the benefit
   catalogue and `hos` has a portal of its own; neither takes part in the
   nomination workflow - neither holds a transition in the server's table - so both
   are excluded from the type rather than given a label they could never show. */
type ReviewRole = Exclude<Role, "admin" | "hos">;

const APPROVE_LABEL: Record<ReviewRole, string> = {
  student: "Submit",
  committee: "Pass to the Category Incharge",
  incharge: "Accept",
};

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

export function ReviewPortal({ role, isHod = false }: { role: ReviewRole; isHod?: boolean }) {
  /* A Head of Department keeps a routing profile beside their queue; nobody else
     on the Committee is routed to, so nobody else sees the tab. */
  const [tab, setTab] = useState<"queue" | "profile">("queue");
  const [queue, setQueue] = useState<NominationSummary[]>([]);
  const [note, setNote] = useState("");
  const [open, setOpen] = useState<NominationDetail | null>(null);
  const [reason, setReason] = useState("");
  const [sheetPending, setSheetPending] = useState(false);
  const [sheetNote, setSheetNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<string | null>(null);

  /* Read inside the poll without making the poll depend on it - see the same
     note in StudentPortal. */
  const openRef = useLatest(open);

  const refresh = useCallback(async () => {
    try {
      const body = await listNominations();
      /* Commit only a real change. A poll that finds the same queue must not
         re-render it, or the list moves under the cursor of whoever is reading. */
      setQueue((prior) =>
        changed(prior, body.nominations, (item) => `${item.id}:${item.stage}:${item.updated_at}`)
          ? body.nominations
          : prior,
      );
      setNote(body.queue_note);
      setError(null);

      // A reviewer can be looking at a nomination someone else has just moved.
      // Refreshing it also refreshes `available_actions`, so the buttons stop
      // offering a decision that is no longer theirs to make.
      const showing = openRef.current;
      if (showing) {
        const summary = body.nominations.find((item) => item.id === showing.id);
        if (summary && summary.updated_at !== showing.updated_at) {
          setOpen(await readNomination(showing.id));
        }
      }
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load the queue.");
    }
  }, [openRef]);

  usePoll(refresh);

  async function openOne(id: string): Promise<void> {
    setReason("");
    setOutcome(null);
    try {
      setOpen(await readNomination(id));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not open that.");
    }
  }

  async function act(action: "approve" | "return" | "reject"): Promise<void> {
    if (!open) return;
    try {
      const moved = await actOnNomination(open.id, action, reason);
      setOutcome(moved.outcome);
      setReason("");
      await refresh();
      setOpen(await readNomination(open.id));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That could not be recorded.");
    }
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
      setSheetNote(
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

  const waiting = queue.filter((item) => item.available_actions.length > 0);
  /* What this Incharge has already settled, which is what the sheet carries. The
     count is taken from the queue rather than fetched, so the button says the
     same number the list above it shows. */
  const settled = queue.filter(
    (item) => item.stage === "accepted" || item.stage === "rejected",
  );
  /* A stored payload is whatever was saved with the nomination, so each panel is
     checked for the shape it actually reads rather than for the key existing. An
     empty object is truthy, and DocumentPacket reads `.supplied.length`. */
  const payload = open?.payload as Partial<PrepareResponse> | undefined;
  const hasPacket = Array.isArray(payload?.packet?.supplied);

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
            Queue {waiting.length > 0 && <span className="tab__count">{waiting.length}</span>}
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

      {showTabs && tab === "profile" ? (
        <HodProfileEditor api={ownProfileApi} />
      ) : (
      <>
      {error && <p className="notice notice--gap">{error}</p>}
      {outcome && <p className="notice notice--met">{outcome}</p>}

      <div className="grid grid--review">
        <section className="panel">
          <header className="panel__head">
            <h2 className="panel__title">Queue</h2>
            <span className="chip chip--unknown">{waiting.length} awaiting you</span>
          </header>
          <p className="fineprint">{note}</p>

          {/* Only the last desk has anywhere to send a result. The Examination
              department updates a grade and the Attendance department applies a
              bonus; neither reads this portal, so the Incharge is the one who
              needs the decisions as a file. Nothing here decides anything - it
              writes down what people already decided (design rules §2, rule 1). */}
          {role === "incharge" && (
            <div className="handover">
              <button
                className="button"
                type="button"
                onClick={takeSheet}
                disabled={sheetPending}
              >
                {sheetPending ? "Building…" : `Download decisions (${settled.length})`}
              </button>
              <p className="fineprint">
                Every accepted and rejected nomination in this category, as an Excel
                file for the Examination and Attendance departments. Returned work is
                not in it: it is back with the student and is not a decision.
              </p>
              {sheetNote && <p className="fineprint">{sheetNote}</p>}
            </div>
          )}

          {queue.length === 0 && <p className="readout__empty">Nothing here yet.</p>}
          <ul className="queue">
            {queue.map((item) => (
              <li key={item.id}>
                <button
                  className={`queue__row ${open?.id === item.id ? "queue__row--on" : ""}`}
                  type="button"
                  onClick={() => openOne(item.id)}
                >
                  {/* The name leads when there is one, with the claim beneath it.
                      With no identity the title is the only thing to lead with, and
                      repeating it underneath would just be the same line twice. */}
                  <span className="queue__title">
                    {item.identity?.is_supplied ? item.identity.display_name : item.title}
                  </span>
                  {item.identity?.is_supplied && (
                    <span className="queue__sub">{item.title}</span>
                  )}
                  <StageBadge stage={item.stage} label={item.stage_label} />
                  {role === "committee" && routeLabel(item.routing) && (
                    <span className="queue__route">{routeLabel(item.routing)}</span>
                  )}
                  {/* Who on the Committee passed it on, before anything is opened:
                      the Incharge reads a Head of Department's pass the way they
                      read a signed file today. */}
                  {item.passed_by && (
                    <span className="queue__passed">
                      Passed by{" "}
                      {item.passed_by.person
                        ? `${item.passed_by.person.name}, ${item.passed_by.person.designation}`
                        : "the Standing Committee"}
                    </span>
                  )}
                  {/* Two lines on purpose. Joined by a middot they wrapped
                      mid-string in a 14rem column, which reads as a mistake;
                      stacked, the handle and the time are two facts a reviewer
                      scans separately anyway. */}
                  <span className="queue__meta">
                    <span>{item.identity?.registration_number || item.student_id}</span>
                    <time dateTime={item.updated_at}>{whenMoment(item.updated_at)}</time>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>

        {/* This is most of the screen before anything is selected, and it used to
            hold one grey sentence in a small box. A reviewer opening the portal
            for the first time should learn what the job is here, because nowhere
            else tells them - and the last line is the one that matters, since
            the whole design rests on it. */}
        {!open && (
          <div className="stack">
            <section className="panel">
              <header className="panel__head">
                <h2 className="panel__title">Pick a nomination from the queue</h2>
              </header>
              <p className="lede">
                Opening one shows what the student claimed, the documents they attached
                and what was read out of each, their note to you, and the points to
                confirm before it moves on.
              </p>
              <p className="fineprint">
                Nothing moves on its own. Every decision here is one you make and
                confirm, and it is recorded with your name against it.
              </p>
            </section>
          </div>
        )}

        {open && (
          <>
            {/* What to verify, on the left, because it is the column a reviewer
                works down. What to verify it against sits beside it rather than
                below it - scrolling between the figure and its source is the
                friction this screen exists to remove. */}
            <div className="stack">
              <Checks
                nominationId={open.id}
                points={open.verification_points ?? []}
                checks={open.checks ?? {}}
                editable={open.available_actions.length > 0}
                role={role}
                onChanged={(checks) => setOpen({ ...open, checks })}
              />

              <section className="panel">
                <header className="panel__head">
                  <h2 className="panel__title">{open.title}</h2>
                  <StageBadge stage={open.stage} label={open.stage_label} />
                </header>
                <p className="fineprint">
                  {open.identity?.registration_number || "Student"} ·{" "}
                  {spokenCategory(open.category)}
                </p>

                {open.passed_by && <PassedBy pass={open.passed_by} />}

                {/* Why this reached this Head of Department: the domain and the words
                    that placed it there, or that the student is theirs. A routing
                    reason is about who reads first, never about the claim. */}
                {role === "committee" && open.routing?.reason && (
                  <div className="route-why">
                    <strong>Why this reached you:</strong> {open.routing.reason}
                    {open.routing.statement && (
                      <p className="fineprint">
                        It fits your own note: {open.routing.statement.summary}
                      </p>
                    )}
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

                {open.available_actions.length > 0 ? (
                  <div className="decision">
                    <label className="field">
                      <span className="field__label">
                        Reason — required to return or reject, recorded either way
                      </span>
                      <textarea
                        className="field__input field__input--area"
                        rows={3}
                        value={reason}
                        placeholder="What the student needs to change, or why this cannot be accepted."
                        onChange={(event) => setReason(event.target.value)}
                      />
                    </label>
                    <div className="actions">
                      {open.available_actions.includes("approve") && (
                        <button
                          className="button button--primary"
                          type="button"
                          onClick={() => act("approve")}
                        >
                          {APPROVE_LABEL[role]}
                        </button>
                      )}
                      {open.available_actions.includes("return") && (
                        <button
                          className="button button--warn"
                          type="button"
                          onClick={() => act("return")}
                          disabled={reason.trim().length === 0}
                        >
                          Return to the student
                        </button>
                      )}
                      {/* Beside the return rather than instead of it: they are
                          different decisions. A return says "fix this and send it
                          again" and leaves the way back open; a rejection settles
                          the claim and no transition leads out of it. Both demand
                          a reason, because a student told only the outcome has
                          been told nothing they can act on. */}
                      {open.available_actions.includes("reject") && (
                        <button
                          className="button button--reject"
                          type="button"
                          onClick={() => act("reject")}
                          disabled={reason.trim().length === 0}
                        >
                          Reject
                        </button>
                      )}
                    </div>
                    <p className="fineprint">
                      Recorded against this nomination with your account and the time, and
                      the next desk sees your name and designation. The decision is yours;
                      this system only writes it down, and writes it nowhere but here.
                    </p>
                  </div>
                ) : (
                  <p className="fineprint">
                    Nothing for you to do — this is settled or is with someone else.
                  </p>
                )}

                <History entries={open.history} />
              </section>
            </div>

            <div className="stack">
              <JourneyStepper stage={open.stage} stageLabel={open.stage_label} history={open.history} />

              <IdentityPanel
                identity={open.identity}
                cgpa={statedFigure(payload, "CGPA")}
                attendance={statedFigure(payload, "Attendance")}
                photo={payload?.evidence?.find((e) => e.visual_assets?.candidate_photo)?.visual_assets?.candidate_photo}
                recordMatch={open.record_match}
              />

              {/* Directly under the stated figures, because it is the answer to
                  the question that panel raises: the student stated these, and
                  this is how they compare to the record. */}
              <RecordMatchPanel match={open.record_match} />

              {/* Keyed on the nomination so switching records remounts the
                  viewer rather than leaving the previous certificate on screen
                  while the next one loads. */}
              <EvidenceViewer
                key={open.id}
                nominationId={open.id}
                readings={payload?.evidence ?? []}
                studentIdentity={open.identity}
              />

              {/* Directly under the page viewer: the full extracted readings and issuer verification links */}
              <Readings readings={payload?.evidence ?? []} />

              {/* Directly under the readings: what each issuer's own page showed when
                  this system opened it, from the server's copies. A reviewer reads
                  the certificate and the issuer's answer about it one above the
                  other, instead of opening the issuer's site in another tab. */}
              <IssuerPages
                key={`captures-${open.id}`}
                captures={open.issuer_captures ?? []}
                readings={payload?.evidence ?? []}
              />

              {/* Directly under the pages, because it is a fact about those pages
                  and not about this student: whether any of them already carries
                  a nomination. A record, never a rule - the criteria do not say
                  whether one achievement may back two benefits
                  (docs/data_gaps.md §7). */}
              <PriorClaims claims={open.prior_claims} readings={payload?.evidence ?? []} />

              {/* Beside the pages for the same reason: whose name each of them
                  carries is a fact about the documents. The Committee makes this
                  comparison by hand today; this is the same comparison, and it
                  settles nothing on its own. */}
              <NameCheck check={open.name_check} />

              {/* Above the packet: the student note */}
              <StudentNote note={payload?.note} />

              {/* No tick handler: the packet is read-only here. What the student
                  marked as held is theirs to state and a reviewer's to confirm,
                  not a reviewer's to edit. */}
              {hasPacket && <DocumentPacket packet={payload!.packet!} />}

              {/* What is not a file, and so is not in the meter above. The
                  reviewer used to have no sight of it at all — the packet listed
                  only documents, and a CGPA the student stated appeared nowhere
                  on this screen. */}
              {hasPacket && (
                <RecordEvidence
                  stated={payload!.packet!.stated_on_record}
                  pending={payload!.packet!.pending}
                />
              )}

              {/* The mapping is the Head of School's judgement (design rules §2),
                  and they sit on the Standing Committee rather than at a desk of
                  their own - so the Committee is where the ranking is acted on.
                  The Incharge sees it too, because the course a benefit lands on
                  is what the Examination department is later handed. A student is
                  shown none of it: it is a proposal, not an outcome. */}
              {(role === "committee" || role === "incharge") &&
                payload?.mapping !== undefined && (
                  <CourseMapping mapping={payload.mapping} />
                )}

              {/* Two panels used to sit here and both are gone.
                  `ReviewWorklist` listed every document the student had not
                  attached, which the packet meter above already counts and which
                  is the student's to act on rather than a reviewer's to confirm.
                  `Ledger` restated the criteria, which the "To verify" column now
                  carries as tickable rows - "CGPA of at least 5.0 · 8.42 · against
                  UMS" is the criterion, the bar and the value in one line. Keeping
                  either would put a second copy of the same list on the screen for
                  a reviewer to reconcile. */}

              {!hasPacket && (
                <section className="panel">
                  <p className="readout__empty">
                    This nomination was saved without a prepared evaluation. The
                    decision is still yours to make; there is simply nothing for the
                    system to show you about it.
                  </p>
                </section>
              )}
            </div>
          </>
        )}
      </div>
      </>
      )}
    </div>
  );
}
