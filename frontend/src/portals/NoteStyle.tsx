/* What the note writer keeps of how this reviewer writes, and forgetting it.
 *
 * Each message a reviewer confirms is kept for them, so "Write it properly" can
 * write the way they do next time: the same words bring back what they sent, and
 * the same kind of note about something else comes out in their shape. This box
 * shows every line kept - only theirs, nobody else can open it - and lets them
 * forget any line, or all of them.
 */

import { useEffect, useState } from "react";
import { ApiError, forgetNoteStyle, forgetNoteStyleLine, getNoteStyle } from "../api/client";
import type { NoteStyle as Kept } from "../api/types";
import { Overlay } from "../components/Overlay";

export function NoteStyle({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [kept, setKept] = useState<Kept | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmAll, setConfirmAll] = useState(false);

  /* Read fresh each time the box opens: a decision confirmed a moment ago may have
     added a line. An answer arriving after the box closed is dropped. */
  useEffect(() => {
    if (!open) return;
    let live = true;
    getNoteStyle()
      .then((body) => {
        if (!live) return;
        setKept(body);
        setError(null);
      })
      .catch((cause) => {
        if (live) setError(cause instanceof ApiError ? cause.message : "What is kept could not be loaded.");
      });
    return () => {
      live = false;
    };
  }, [open]);

  async function forgetOne(id: number): Promise<void> {
    setBusy(true);
    try {
      await forgetNoteStyleLine(id);
      setKept((prior) => (prior ? { ...prior, lines: prior.lines.filter((line) => line.id !== id) } : prior));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That line could not be forgotten.");
    } finally {
      setBusy(false);
    }
  }

  async function forgetEverything(): Promise<void> {
    setBusy(true);
    try {
      await forgetNoteStyle();
      setKept((prior) => (prior ? { ...prior, lines: [] } : prior));
      setConfirmAll(false);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "It could not be forgotten.");
    } finally {
      setBusy(false);
    }
  }

  /* Closing drops a half-made "forget all", so the box never reopens armed. */
  function close(): void {
    setConfirmAll(false);
    onClose();
  }

  const lines = kept?.lines ?? [];

  return (
    <Overlay
      open={open}
      onClose={close}
      title="How you write"
      subtitle={
        kept ? `${lines.length} of ${kept.limit} messages kept, newest first` : "Messages you confirmed"
      }
      size="md"
      footer={
        <>
          {lines.length > 0 &&
            (confirmAll ? (
              <button className="button button--reject" type="button" onClick={forgetEverything} disabled={busy}>
                Confirm: forget all {lines.length}
              </button>
            ) : (
              <button className="button button--quiet" type="button" onClick={() => setConfirmAll(true)} disabled={busy}>
                Forget all
              </button>
            ))}
          <button className="button" type="button" onClick={close}>
            Close
          </button>
        </>
      }
    >
      <p className="fineprint">
        Each message you confirm is kept here, so "Write it properly" writes the way you do: the same
        words bring back what you sent, and a note about something else comes out in your shape. It
        keeps nothing that names a student, no date or number you did not type, and nobody else can
        see these.
      </p>
      {error && <p className="notice notice--gap">{error}</p>}
      {!kept && !error && <p className="fineprint">Loading…</p>}
      {kept && lines.length === 0 && (
        <p className="style-empty">
          Nothing kept yet. Confirm a decision with a message and it will appear here.
        </p>
      )}
      {lines.length > 0 && (
        <ul className="style-lines">
          {lines.map((line) => (
            <li key={line.id} className="style-line">
              <div className="style-line__head">
                <span className="chip">{line.decision}</span>
                {line.reused_for_similar && (
                  <span className="style-line__tag">Also used for similar notes</span>
                )}
                <button
                  className="button button--quiet style-line__forget"
                  type="button"
                  onClick={() => forgetOne(line.id)}
                  disabled={busy}
                >
                  Forget
                </button>
              </div>
              {line.typed ? (
                <p className="style-line__typed">
                  You typed <q>{line.typed}</q>
                </p>
              ) : (
                <p className="style-line__typed">Written by you</p>
              )}
              <p className="style-line__message">{line.message}</p>
            </li>
          ))}
        </ul>
      )}
    </Overlay>
  );
}
