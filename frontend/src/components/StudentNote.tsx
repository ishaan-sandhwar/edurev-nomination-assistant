/* What the student said, and the English the committee will read.
 *
 * The panel exists because some claims are not in any document. Where an event
 * happened, which minute of a recording matters, which credit belongs to which
 * client - a student knows these and no certificate prints them. Today that
 * either goes unsaid or arrives as a paragraph the reviewer has to mine.
 *
 * Every nomination carries one, and every note is read in English before it is
 * sent. Students write these the way they talk - Hinglish, Punjabi, English with
 * another language's grammar underneath - and a reviewer working through forty
 * of them reads the fluent ones more carefully than the rest. That is a fairness
 * problem before it is a convenience one, which is why the step is not optional
 * and not skippable.
 *
 * **The student sees the English before anyone else does.** That is the whole
 * shape of this component: type, check, accept. A rewrite nobody showed them
 * would put words in their mouth in front of the people deciding their
 * nomination, and they would never know which version was read. So the accept
 * step is a real click on a version they can edit, and their own text travels
 * with it and is shown under it in the reviewer's panel.
 *
 * The check happens in a box over the page, not under the note: opened in place it
 * pushed everything below it down by a screen and left the other half of the page
 * empty beside it (26 September 2026). Once confirmed, the panel keeps one line of
 * what the committee will read, with a way back into the box.
 *
 * The host is printed beside every link on purpose. A reviewer should see where
 * an address goes before clicking it, and the link opens in its own tab with the
 * opener severed - it was typed by somebody outside this system, and the portal
 * hands it over rather than vouching for it.
 */

import { useState } from "react";
import { ApiError, polishNote } from "../api/client";
import type { AchievementIn, NoteReading, PolishedNote } from "../api/types";
import { safeHref } from "../api/links";
import { InfoButton } from "./InfoButton";
import { Overlay } from "./Overlay";
import "./StudentNote.css";

const MAX_NOTE_CHARS = 2000;

/* Mirrors src/committee/polish.survives so the student is told immediately
   rather than at save time. The server runs the same check and is the one that
   decides; this is only here so the answer arrives while they are still looking
   at the sentence they changed. */
const URL_PATTERN = /\bhttps?:\/\/[^\s<>"']+/gi;
const NUMBER_PATTERN = /\d[\d,]*(?:\.\d+)?/g;
/* "06" is the single digit 6 with a zero in front, no more guarded than "6" is -
   except inside a date like 06/10/2026, where it is a day or a month. */
const PADDED_DIGIT = /^0+\d$/;
const DATE_JOINERS = "/-.";

function partOfDate(text: string, start: number, end: number): boolean {
  const after = text.slice(end, end + 2);
  const before = text.slice(Math.max(start - 2, 0), start);
  const joinedAfter = after.length === 2 && DATE_JOINERS.includes(after[0]) && /\d/.test(after[1]);
  const joinedBefore =
    before.length === 2 && DATE_JOINERS.includes(before[1]) && /\d/.test(before[0]);
  return joinedAfter || joinedBefore;
}

function facts(text: string): string[] {
  const urls = (text.match(URL_PATTERN) ?? []).map((url) => url.replace(/[.,;:!?)\]}'"]+$/, ""));
  const withoutLinks = text.replace(URL_PATTERN, " ");
  const numbers: string[] = [];
  for (const match of withoutLinks.matchAll(NUMBER_PATTERN)) {
    const value = match[0].replace(/,/g, "");
    if (value.replace(".", "").length < 2) continue;
    const start = match.index ?? 0;
    if (PADDED_DIGIT.test(value) && !partOfDate(withoutLinks, start, start + match[0].length)) {
      continue;
    }
    numbers.push(value);
  }
  return [...urls, ...numbers];
}

function missingFrom(original: string, english: string): string[] {
  const kept = new Set(facts(english));
  return [...new Set(facts(original))].filter((fact) => !kept.has(fact));
}

function NotePointers({ note }: { note: NoteReading | undefined }) {
  if (!note?.has_pointers) return null;

  return (
    <div className="note__pointers">
      {note.links.length > 0 && (
        <ul className="note__links">
          {note.links.map((link) => (
            <li key={link.url} className="note__link">
              <a href={safeHref(link.url)} target="_blank" rel="noopener noreferrer">
                {link.host}
              </a>
              {link.label && <span className="note__label">{link.label}</span>}
            </li>
          ))}
        </ul>
      )}

      {note.times.length > 0 && (
        <p className="note__times">
          <span className="note__times-label">Times mentioned</span>
          {note.times.map((time) => (
            <span key={time} className="note__time">
              {time}
            </span>
          ))}
        </p>
      )}
    </div>
  );
}

/* The scan points, drawn the same way on both sides of the desk so the student
   is looking at exactly what the reviewer will look at. Labelled rather than
   left to speak for itself: a reader who takes these for the claim instead of
   an index into it is the failure this whole panel is arranged to avoid. */
function NoteClaims({ claims }: { claims: string[] | undefined }) {
  if (!claims || claims.length === 0) return null;

  return (
    <div className="note__claims">
      <p className="note__claimshead">What is being claimed</p>
      <ul>
        {claims.map((claim) => (
          <li key={claim}>{claim}</li>
        ))}
      </ul>
    </div>
  );
}

export function NoteField({
  achievement,
  note,
  english,
  claims,
  confirmed,
  onChange,
  onEnglishChange,
  onClaimsChange,
  onConfirmedChange,
}: {
  achievement: AchievementIn;
  note: NoteReading | undefined;
  english: string;
  claims: string[];
  confirmed: boolean;
  onChange: (next: AchievementIn) => void;
  onEnglishChange: (next: string) => void;
  onClaimsChange: (next: string[]) => void;
  onConfirmedChange: (next: boolean) => void;
}) {
  const [result, setResult] = useState<PolishedNote | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  const typed = achievement.student_note ?? "";
  const dropped = english.trim() ? missingFrom(typed, english) : [];

  /* Editing the note invalidates whatever was checked: the confirmation was for
     the text that was shown, not for what replaced it. */
  function edit(next: string): void {
    onChange({ ...achievement, student_note: next });
    if (confirmed) onConfirmedChange(false);
    if (result) setResult(null);
    onEnglishChange("");
    onClaimsChange([]);
  }

  /* Editing the English drops the points with it. They index the text they were
     made from, and an index left pointing at a sentence that has since changed
     is worse than no index at all. Checking again rebuilds them. */
  function editEnglish(next: string): void {
    onEnglishChange(next);
    onConfirmedChange(false);
    if (claims.length > 0) onClaimsChange([]);
  }

  async function check(): Promise<void> {
    setPending(true);
    setFailure(null);
    try {
      const polished = await polishNote(typed);
      setResult(polished);
      onEnglishChange(polished.english);
      onClaimsChange(polished.claims);
      onConfirmedChange(false);
      setChecking(true);
    } catch (cause) {
      setFailure(
        cause instanceof ApiError ? cause.message : "The note could not be checked just now.",
      );
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Your note to the committee</h2>
        <span className={`chip ${confirmed ? "chip--met" : "chip--unknown"}`}>
          {confirmed ? "ready to send" : "needs checking"}
        </span>
        <InfoButton
          title="Your note to the committee"
          text="Some things are not on a certificate: where the work happened, how it was done, which minute of a recording matters, which credit belongs to which client. Write those here, in whatever language you think in - Hindi, English or both."
        />
      </header>

      <label className="field">
        <span className="field__label">What you want them to know</span>
        <textarea
          className="field__input field__input--area"
          rows={4}
          maxLength={MAX_NOTE_CHARS}
          value={typed}
          placeholder="Where the work happened, how it was done, links, the minute of a recording that matters."
          onChange={(event) => edit(event.target.value)}
        />
      </label>

      <div className="actions">
        <button
          className="button"
          type="button"
          onClick={check}
          disabled={pending || !typed.trim()}
        >
          {pending ? "Reading it…" : english ? "Check it again" : "Put it into English"}
        </button>
      </div>

      {failure && <p className="notice notice--gap">{failure}</p>}

      {/* One line where the box used to open: what the committee will read, and
          the way back to it. */}
      {english && (
        <div className={`note__summary ${confirmed ? "note__summary--done" : ""}`}>
          <div className="note__summary-text">
            <span className="note__summary-label">
              {confirmed ? "The committee will read" : "English version, not confirmed yet"}
            </span>
            <span className="note__summary-english">{english}</span>
          </div>
          <button className="button button--quiet" type="button" onClick={() => setChecking(true)}>
            {confirmed ? "Change" : "Check and confirm"}
          </button>
        </div>
      )}

      <Overlay
        open={checking && Boolean(english)}
        onClose={() => setChecking(false)}
        title="Check the English version"
        subtitle="Only you can say it means what you meant."
        size="md"
        footer={
          <>
            <button className="button button--quiet" type="button" onClick={() => setChecking(false)}>
              {confirmed ? "Close" : "Not yet"}
            </button>
            <button
              className="button button--primary"
              type="button"
              onClick={() => {
                onConfirmedChange(true);
                setChecking(false);
              }}
              disabled={confirmed || !english.trim() || dropped.length > 0}
            >
              {confirmed ? "Confirmed" : "This is what I mean — confirm"}
            </button>
          </>
        }
      >
        <div className="note__check">
          <p className="note__checkhead">
            {result?.rewritten
              ? "This is what the committee will read. Change anything that is wrong."
              : "Your own words are being sent, unchanged."}
          </p>

          {result?.rewritten && result.source_language && (
            <p className="fineprint">Read as {result.source_language}.</p>
          )}

          {result && !result.rewritten && result.error && (
            <p className="notice notice--unknown">{result.error}</p>
          )}

          <NoteClaims claims={claims} />

          <label className="field">
            <span className="field__label">English version</span>
            <textarea
              className="field__input field__input--area"
              rows={Math.min(8, Math.max(3, Math.ceil(english.length / 70) + english.split("\n").length))}
              maxLength={MAX_NOTE_CHARS}
              value={english}
              onChange={(event) => editEnglish(event.target.value)}
            />
          </label>

          {result && result.uncertain.length > 0 && (
            <div className="note__uncertain">
              <p className="fineprint">Parts that were not clear — check these read right:</p>
              <ul>
                {result.uncertain.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          )}

          {dropped.length > 0 && (
            <p className="notice notice--gap">
              The English is missing something your note said: {dropped.join(", ")}. Put it
              back before you confirm.
            </p>
          )}

          <details className="note__yours">
            <summary>What you typed</summary>
            <p className="note__text">{typed}</p>
          </details>

          <p className="fineprint">
            Your own words are stored with it and shown to the committee underneath.
          </p>
        </div>
      </Overlay>

      {note?.has_pointers && (
        <p className="fineprint">Lifted to the top of what the committee reads:</p>
      )}
      <NotePointers note={note} />
    </section>
  );
}

/* The claim's description, on the reviewer's side, shown as the student saved it.
   They typed it or kept the one drafted from their documents; either way it is
   theirs and unchecked, so it sits beside the note and is labelled the same way. */
export function ClaimDescription({ text }: { text: string | undefined }) {
  if (!text || !text.trim()) return null;

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">The student&rsquo;s description</h2>
        <span className="chip chip--unknown">their words, not checked</span>
      </header>
      <p className="note__text">{text}</p>
    </section>
  );
}

/* The reviewer's side: the pointers, the English, and the student's own text
   under it. Both are shown because only the student can say the English is
   right, and only the original can show what they actually wrote. */
export function StudentNote({ note }: { note: NoteReading | undefined }) {
  if (!note || !note.text.trim()) return null;

  const original = note.original?.trim();
  const differs = Boolean(note.was_rewritten && original && original !== note.text.trim());

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">What the student says</h2>
        <span className="chip chip--unknown">their words, not checked</span>
        <InfoButton
          title="What the student says"
          text="Written by the student and shown as they confirmed it. Nothing in it has been checked, and any links in it are theirs, not this portal's."
        />
      </header>

      <NotePointers note={note} />

      {/* Points first, then the sentences. A reviewer working through a queue
          scans these to know what they are looking at; the text below is what a
          claim actually gets checked against, and it is never collapsed. */}
      <NoteClaims claims={note.claims} />

      {/* `white-space: pre-wrap` in the stylesheet, so the student's own line
          breaks survive. They are how the note was organised. */}
      <p className="note__text">{note.text}</p>

      {differs && (
        <details className="note__original">
          <summary>What the student typed</summary>
          <p className="note__text">{original}</p>
          <p className="fineprint">
            The English above was prepared from this and confirmed by the student before
            it was sent. Where the two disagree, this is what they wrote.
          </p>
        </details>
      )}

    </section>
  );
}
