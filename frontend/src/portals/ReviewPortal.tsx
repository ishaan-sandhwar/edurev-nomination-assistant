/* The reviewer portal — one component for the Standing Committee and the Head of
 * School.
 *
 * They are the same screen because the difference between them is authorization,
 * not layout, and the server already expresses it. Every nomination arrives with
 * `available_actions` for the calling role, and the buttons are drawn from that
 * list. So the interface cannot offer a move the API would refuse, and the rule
 * "only the Committee passes work to the Head of School" is stated in exactly one
 * place — the transition table — rather than restated here where it could drift.
 *
 * The queue itself is the server's answer too. A nomination the Committee
 * returned is not in the Head of School's list because the query does not select
 * it, not because this component filters it out afterwards.
 *
 * Nothing here decides anything on its own. Returning demands a reason, because a
 * student who is told "returned" and nothing else has been given no way forward,
 * and design rules §2 rule 7 asks for remediation rather than discouragement.
 */

import { useCallback, useState } from "react";
import { EvidenceViewer } from "../components/EvidenceViewer";
import { ApiError, actOnNomination, listNominations, readNomination } from "../api/client";
import type { NominationDetail, NominationSummary, PrepareResponse, Role } from "../api/types";
import { CourseMapping, DocumentPacket } from "../components/Panels";
import { Checks } from "./Checks";
import { Readings } from "./Readings";
import { changed, useLatest, usePoll } from "../usePoll";
import { IdentityPanel } from "./Identity";
import { History, StageBadge } from "./Shared";

/* The roles that actually reach this screen. `admin` maintains the benefit
   catalogue and takes no part in the nomination workflow — it holds no transition
   in the server's table — so it is excluded from the type rather than given a
   label it could never show. */
type ReviewRole = Exclude<Role, "admin">;

const APPROVE_LABEL: Record<ReviewRole, string> = {
  student: "Submit",
  committee: "Pass to the Head of School",
  hod: "Accept",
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

export function ReviewPortal({ role }: { role: ReviewRole }) {
  const [queue, setQueue] = useState<NominationSummary[]>([]);
  const [note, setNote] = useState("");
  const [open, setOpen] = useState<NominationDetail | null>(null);
  const [reason, setReason] = useState("");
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

  async function act(action: "approve" | "return"): Promise<void> {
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

  const waiting = queue.filter((item) => item.available_actions.length > 0);
  /* A stored payload is whatever was saved with the nomination, so each panel is
     checked for the shape it actually reads rather than for the key existing. An
     empty object is truthy, and DocumentPacket reads `.supplied.length`. */
  const payload = open?.payload as Partial<PrepareResponse> | undefined;
  const hasPacket = Array.isArray(payload?.packet?.supplied);

  return (
    <div className="portal">
      {error && <p className="notice notice--gap">{error}</p>}
      {outcome && <p className="notice notice--met">{outcome}</p>}

      <div className="grid grid--review">
        <section className="panel">
          <header className="panel__head">
            <h2 className="panel__title">Queue</h2>
            <span className="chip chip--unknown">{waiting.length} awaiting you</span>
          </header>
          <p className="fineprint">{note}</p>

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
                  <span className="queue__meta">
                    {item.identity?.registration_number || item.student_id} ·{" "}
                    {item.updated_at.replace("T", " ")}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>

        {!open && (
          <div className="stack">
            <section className="panel">
              <p className="readout__empty">Choose a nomination to review it.</p>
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
                  {open.student_id} · {open.category.replace(/_/g, " ")}
                </p>

                {open.reason && (
                  <p className="notice notice--unknown">
                    <strong>Last returned for:</strong> {open.reason}
                  </p>
                )}

                {open.available_actions.length > 0 ? (
                  <div className="decision">
                    <label className="field">
                      <span className="field__label">
                        Reason — required to return, recorded either way
                      </span>
                      <textarea
                        className="field__input field__input--area"
                        rows={3}
                        value={reason}
                        placeholder="What the student needs to change."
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
                    </div>
                    <p className="fineprint">
                      Recorded against this nomination with your role and the time. The
                      decision is yours; this system only writes it down, and writes it
                      nowhere but here.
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
              <IdentityPanel
                identity={open.identity}
                cgpa={statedFigure(payload, "CGPA")}
                attendance={statedFigure(payload, "Attendance")}
              />

              {/* Keyed on the nomination so switching records remounts the
                  viewer rather than leaving the previous certificate on screen
                  while the next one loads. */}
              <EvidenceViewer key={open.id} nominationId={open.id} />

              {/* Directly under the page it was read from: the values, and the
                  issuer's own address with the identifier already in it. */}
              <Readings readings={payload?.evidence ?? []} />

              {hasPacket && <DocumentPacket packet={payload!.packet!} />}

              {/* The course suggestions are the Head of School's to act on - §2
                  gives them the mapping decision - so the Committee is not shown a
                  ranking it has no say over. */}
              {role === "hod" && payload?.mapping !== undefined && (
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
    </div>
  );
}
