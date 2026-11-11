/* A reviewer's decision on one nomination: choose the move, say why, confirm.
 *
 * Three things make this faster for a desk working through a hundred forms:
 *
 *   - quick reasons, one tap each, and the packet's own missing documents as
 *     ready-made "add this" items for a hold or a return;
 *   - "Write it properly": the few words typed ("reject no proof") are written out
 *     as a clear message to the student on this server, and checked there - it may
 *     not add a reason, a number or a verdict on a document. It learns from the
 *     messages this reviewer confirms, so it comes to write the way they do
 *     ("How you write" shows what it keeps, and forgets on request);
 *   - a hold with a deadline for what is incomplete, which keeps the nomination on
 *     this desk while the student adds what was asked.
 *
 * It opens on the move the reviewer pressed in the bar over the nomination, so
 * the choice is already made and the box asks only for what that move needs
 * (10 November 2026). The other moves stay one press away at its top.
 *
 * Nothing moves until the reviewer presses the confirm button, which names the
 * move (design rules §2, rule 6). The written message is a suggestion in the box,
 * editable, and "Undo" puts their own words back.
 */

import { useMemo, useState } from "react";
import { ApiError, actOnNomination, writeReviewNote } from "../api/client";
import type { Exemption, NominationDetail, WorkflowAction } from "../api/types";
import { MOVE_EFFECT, MOVE_LABEL, MOVE_SIGN, movesFor } from "./decisionKit";
import type { ReviewRole } from "./decisionKit";
import { NoteStyle } from "./NoteStyle";

const MAX_HOLD_DAYS = 30;
const DEFAULT_HOLD_DAYS = 7;

const FIELD_LABEL: Record<string, string> = {
  approve: "Message to the student (optional)",
  hold: "What the student should add",
  extend: "Note on the new deadline (optional)",
  return: "What the student should change",
  reject: "Why it is not accepted",
};

const QUICK: Record<string, string[]> = {
  approve: ["Documents checked", "Criteria met", "Issuer confirmed the certificate"],
  hold: ["Undertaking form", "Completion certificate", "Result page showing the position", "Clear copy of the document", "Fee receipt"],
  extend: ["More time given on request"],
  return: ["Document not readable", "Wrong category", "Name differs from the record - add a note", "Undertaking form missing"],
  reject: [
    "No valid proof submitted",
    "Participation only, no position",
    "Criteria not met",
    "Already used for another benefit",
    "Claimed after the deadline",
  ],
};

/* What the Committee grants on passing a nomination on (his word, 6 October 2026):
   the course, and how much of it. The server words the line the Incharge reads
   (src/workflow/grant.py); these are only the choices. */
const EXEMPTION_CHOICES: [Exemption, string][] = [
  ["course", "The whole course"],
  ["all_ca", "Every CA"],
  ["some_ca", "Some of the CAs"],
  ["none", "Not a course or CA benefit"],
];
const CA_NUMBERS = [1, 2, 3];

function asDate(moment: Date): string {
  const month = String(moment.getMonth() + 1).padStart(2, "0");
  const day = String(moment.getDate()).padStart(2, "0");
  return `${moment.getFullYear()}-${month}-${day}`;
}

function dateAfter(daysAhead: number, from: Date = new Date()): string {
  const moment = new Date(from);
  moment.setDate(moment.getDate() + daysAhead);
  return asDate(moment);
}

/* Giving more time starts from the deadline already set, when it is still ahead:
   a week past it, within the longest a hold may last. The server refuses anything
   not later than the current deadline. */
function extensionDates(holdUntil: string | undefined): { first: string; start: string } {
  const current = holdUntil ? new Date(holdUntil) : null;
  const ahead = current && !Number.isNaN(current.getTime()) && current > new Date();
  if (!ahead) return { first: dateAfter(1), start: dateAfter(DEFAULT_HOLD_DAYS) };
  const first = dateAfter(1, current);
  const wanted = dateAfter(DEFAULT_HOLD_DAYS, current);
  const latest = dateAfter(MAX_HOLD_DAYS);
  return { first, start: wanted < latest ? wanted : latest };
}

export function Decision({
  open,
  role,
  initialMove = null,
  onMoved,
  onError,
}: {
  open: NominationDetail;
  role: ReviewRole;
  /* The move pressed in the bar over the nomination, already chosen when the box
     opens. Null where the box was opened to choose one. */
  initialMove?: WorkflowAction | null;
  onMoved: (outcome: string) => void;
  onError: (message: string) => void;
}) {
  /* In the order the bar lists them, so a move is in the same place in both. */
  const moves = movesFor(open.available_actions, role);
  const [move, setMove] = useState<WorkflowAction | null>(
    initialMove && moves.includes(initialMove) ? initialMove : null,
  );
  const [text, setText] = useState("");
  const [original, setOriginal] = useState<string | null>(null);
  const [writeNote, setWriteNote] = useState<string | null>(null);
  const [writing, setWriting] = useState(false);
  const [until, setUntil] = useState(() =>
    initialMove === "extend"
      ? extensionDates(open.hold?.until).start
      : dateAfter(DEFAULT_HOLD_DAYS),
  );
  const [sending, setSending] = useState(false);
  const [styleOpen, setStyleOpen] = useState(false);
  const [exemption, setExemption] = useState<Exemption | "">("");
  const [course, setCourse] = useState("");
  const [cas, setCas] = useState<number[]>([]);

  /* What the packet itself says is missing, as ready "add this" items. */
  const missing = useMemo(() => {
    const payload = open.payload as { packet?: { missing?: { label?: string }[] } } | undefined;
    return (payload?.packet?.missing ?? [])
      .map((item) => item.label ?? "")
      .filter((label) => label.length > 0)
      .slice(0, 6);
  }, [open.payload]);

  if (moves.length === 0) {
    return (
      <p className="fineprint">Nothing for you to do - this is settled or is with someone else.</p>
    );
  }

  const extension = extensionDates(open.hold?.until);
  const needsText = move === "hold" || move === "return" || move === "reject";
  const needsDate = move === "hold" || move === "extend";
  /* Only the Committee's pass to the Incharge says what is granted. */
  const needsGrant = move === "approve" && role === "committee";
  const grantComplete =
    exemption !== "" &&
    (exemption === "none" || course.trim().length > 0) &&
    (exemption !== "some_ca" || cas.length > 0);
  const ready =
    move !== null &&
    (!needsText || text.trim().length > 0) &&
    (!needsDate || until !== "") &&
    (!needsGrant || grantComplete);

  /* Where the keyboard starts when the box opens on a move: what that move needs
     first. A dialog gives its first `autofocus` element the focus as it opens, and
     React's own autoFocus runs before the dialog is open, so the attribute is set
     by hand. Only for the move the box opened on - choosing another inside the box
     must not pull the focus from where the reviewer is. */
  const startsHere = (wanted: boolean) => (element: HTMLElement | null) => {
    if (element && wanted && move === initialMove) element.setAttribute("autofocus", "");
  };

  function choose(next: WorkflowAction): void {
    setMove(next);
    setWriteNote(null);
    setOriginal(null);
    setUntil(next === "extend" ? extension.start : dateAfter(DEFAULT_HOLD_DAYS));
  }

  function add(phrase: string): void {
    setText((prior) => (prior.trim() ? `${prior.trim().replace(/[.,;]$/, "")}, ${phrase.toLowerCase()}` : phrase));
  }

  async function writeOut(): Promise<void> {
    if (!move || text.trim().length < 2) return;
    setWriting(true);
    setWriteNote(null);
    try {
      const written = await writeReviewNote(
        open.id,
        move,
        text,
        needsGrant && exemption !== ""
          ? { exemption, course: course.trim(), cas: exemption === "some_ca" ? cas : [] }
          : null,
      );
      if (written.method === "assistant" && written.message) {
        /* The first words typed are what the message was written from; pressing
           it again on the written message must not replace them. */
        if (original === null) setOriginal(text);
        setText(written.message);
        setWriteNote(
          `${written.note || "Written out by the assistant on this server."} Read it, change anything, then confirm.`,
        );
      } else {
        setWriteNote(written.note || "Your words are kept as they are.");
        if (written.message) setText(written.message);
      }
    } catch (cause) {
      setWriteNote(cause instanceof ApiError ? cause.message : "The assistant could not write this out.");
    } finally {
      setWriting(false);
    }
  }

  async function confirm(): Promise<void> {
    if (!move || !ready) return;
    setSending(true);
    try {
      /* Sent with the few words it was written from, so the writer learns how
         this reviewer says it. Nothing is kept that names the student. */
      const moved = await actOnNomination(
        open.id,
        move,
        text.trim(),
        "",
        needsDate ? until : "",
        original ?? "",
        [],
        needsGrant && exemption !== ""
          ? { exemption, course: course.trim(), cas: exemption === "some_ca" ? cas : [] }
          : null,
      );
      setMove(null);
      setText("");
      setOriginal(null);
      setWriteNote(null);
      setExemption("");
      setCourse("");
      setCas([]);
      onMoved(moved.outcome);
    } catch (cause) {
      onError(cause instanceof ApiError ? cause.message : "That could not be recorded.");
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="decision">
      <div className="decision__moves" role="radiogroup" aria-label="Your decision">
        {moves.map((action) => (
          <button
            key={action}
            type="button"
            role="radio"
            aria-checked={move === action}
            className={`decision__move decision__move--${action} ${move === action ? "decision__move--on" : ""}`}
            onClick={() => choose(action)}
          >
            <span className="chip__sign" aria-hidden="true">
              {MOVE_SIGN[action]}
            </span>
            {MOVE_LABEL[action][role]}
          </button>
        ))}
      </div>

      {move && (
        <>
          <p className="decision__effect">{MOVE_EFFECT[move][role]}</p>

          {needsGrant && (
            <fieldset className="decision__grant">
              <legend className="field__label">What is granted</legend>
              <div className="decision__grant-how" role="radiogroup" aria-label="How much of the course">
                {EXEMPTION_CHOICES.map(([value, label], index) => (
                  <label key={value} className={`choice ${exemption === value ? "choice--on" : ""}`}>
                    <input
                      ref={startsHere(index === 0)}
                      type="radio"
                      name="exemption"
                      value={value}
                      checked={exemption === value}
                      onChange={() => {
                        setExemption(value);
                        if (value !== "some_ca") setCas([]);
                      }}
                    />
                    <span className="choice__name">{label}</span>
                  </label>
                ))}
              </div>
              {exemption === "some_ca" && (
                <div className="decision__grant-cas" aria-label="Which CAs">
                  {CA_NUMBERS.map((number) => (
                    <label key={number} className={`choice ${cas.includes(number) ? "choice--on" : ""}`}>
                      <input
                        type="checkbox"
                        checked={cas.includes(number)}
                        onChange={(event) =>
                          setCas((prior) =>
                            event.target.checked
                              ? [...prior, number].sort((left, right) => left - right)
                              : prior.filter((item) => item !== number),
                          )
                        }
                      />
                      <span className="choice__name">CA {number}</span>
                    </label>
                  ))}
                </div>
              )}
              {exemption !== "" && exemption !== "none" && (
                <label className="field">
                  <span className="field__label">Course (code or name)</span>
                  <input
                    className="field__input"
                    type="text"
                    maxLength={120}
                    value={course}
                    placeholder="e.g. CSE326 or Internet Programming"
                    onChange={(event) => setCourse(event.target.value)}
                  />
                </label>
              )}
            </fieldset>
          )}

          <label className="field">
            <span className="field__label">{FIELD_LABEL[move]}</span>
            <textarea
              ref={startsHere(needsText)}
              className="field__input field__input--area"
              rows={needsGrant ? 3 : 4}
              maxLength={2000}
              value={text}
              placeholder={
                move === "reject"
                  ? 'A few words are enough - e.g. "no proof". Then press Write it properly.'
                  : "A few words are enough. Then press Write it properly."
              }
              onChange={(event) => setText(event.target.value)}
            />
          </label>

          <div className="decision__quick" aria-label="Quick reasons">
            {(move === "hold" || move === "return") &&
              missing.map((label) => (
                <button key={`missing-${label}`} type="button" className="decision__chip decision__chip--missing" onClick={() => add(label)}>
                  + {label}
                </button>
              ))}
            {(QUICK[move] ?? [])
              .filter((phrase) => !missing.some((label) => label.toLowerCase() === phrase.toLowerCase()))
              .map((phrase) => (
              <button key={phrase} type="button" className="decision__chip" onClick={() => add(phrase)}>
                {phrase}
              </button>
            ))}
          </div>

          <div className="decision__assist">
            <button
              className="button"
              type="button"
              onClick={writeOut}
              disabled={writing || text.trim().length < 2}
            >
              {writing ? "Writing…" : "Write it properly"}
            </button>
            {original !== null && (
              <button
                className="button button--quiet"
                type="button"
                onClick={() => {
                  setText(original);
                  setOriginal(null);
                  setWriteNote(null);
                }}
              >
                Undo
              </button>
            )}
            <button
              className="button button--quiet decision__style"
              type="button"
              onClick={() => setStyleOpen(true)}
              aria-haspopup="dialog"
            >
              How you write
            </button>
            {writeNote && <span className="fineprint decision__assist-note">{writeNote}</span>}
          </div>

          {needsDate && (
            <label className="field decision__date">
              <span className="field__label">
                {move === "hold" ? "Student has until the end of" : "New deadline: the end of"}
              </span>
              <input
                className="field__input"
                type="date"
                value={until}
                min={move === "extend" ? extension.first : dateAfter(1)}
                max={dateAfter(MAX_HOLD_DAYS)}
                onChange={(event) => setUntil(event.target.value)}
              />
            </label>
          )}

          <div className="actions decision__confirm">
            <button
              ref={startsHere(!needsText && !needsGrant)}
              className={`button ${move === "reject" ? "button--reject" : move === "return" || move === "hold" ? "button--warn" : "button--primary"}`}
              type="button"
              onClick={confirm}
              disabled={!ready || sending}
            >
              {sending ? "Recording…" : `Confirm: ${MOVE_LABEL[move][role]}`}
            </button>
            <button className="button button--quiet" type="button" onClick={() => setMove(null)} disabled={sending}>
              Cancel
            </button>
          </div>
          <NoteStyle open={styleOpen} onClose={() => setStyleOpen(false)} />
          <p className="fineprint">
            Recorded with your name and the time. This portal only writes it down, and
            writes it nowhere but here.
          </p>
        </>
      )}
    </div>
  );
}
