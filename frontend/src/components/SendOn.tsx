/* Send a nomination on to another Head of Department.
 *
 * The supervising faculty's rule (5 October 2026): every nomination comes first to
 * the student's own Head of Department, who keeps it or sends it on. The list here
 * is built on the server from what the claim is about - Heads of Department who
 * cover its subject, best fit first, each with why and how full their desk is -
 * and a full desk cannot be chosen. Sending moves who reads it and nothing else.
 */

import { useEffect, useState } from "react";
import { ApiError, forwardNomination, listForwardOptions } from "../api/client";
import type { ForwardOptions } from "../api/types";
import { Overlay } from "./Overlay";
import "./SendOn.css";

export function SendOn({
  nominationId,
  onSent,
}: {
  nominationId: string;
  onSent: (message: string) => void;
}) {
  const [choices, setChoices] = useState<ForwardOptions | null>(null);
  const [to, setTo] = useState("");
  const [note, setNote] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    listForwardOptions(nominationId, controller.signal)
      .then((found) => {
        setChoices(found);
        setTo("");
      })
      .catch(() => {
        /* Not this desk's to send on - the control simply does not appear. */
        if (!controller.signal.aborted) setChoices(null);
      });
    return () => controller.abort();
  }, [nominationId]);

  if (!choices) return null;
  const chosen = choices.options.find((option) => option.subject_id === to);

  async function send(): Promise<void> {
    if (!chosen) return;
    setPending(true);
    setError(null);
    try {
      const sent = await forwardNomination(nominationId, chosen.subject_id, note);
      setConfirming(false);
      onSent(sent.outcome);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "It could not be sent.");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="send-on">
      <span className="send-on__label">
        {choices.domain_label ? `About ${choices.domain_label}.` : ""} Send to
      </span>
      {choices.options.length === 0 ? (
        <span className="send-on__none">{choices.note || "Nobody else to send it to."} It stays with you.</span>
      ) : (
        <>
          <select
            className="field__input send-on__select"
            value={to}
            onChange={(event) => setTo(event.target.value)}
            aria-label="Send to which Head of Department"
          >
            <option value="">Keep it with me</option>
            {choices.options.map((option) => (
              <option key={option.subject_id} value={option.subject_id} disabled={option.full}>
                {option.name}
                {option.department ? ` · ${option.department}` : ""} · {option.why} ·{" "}
                {option.full
                  ? `full (${option.open} waiting, max ${option.capacity})`
                  : option.capacity
                    ? `${option.open} waiting · max ${option.capacity}`
                    : `${option.open} waiting`}
              </option>
            ))}
          </select>
          <button
            className="button button--primary"
            type="button"
            disabled={!chosen}
            onClick={() => setConfirming(true)}
          >
            Send
          </button>
        </>
      )}

      <Overlay
        open={confirming && Boolean(chosen)}
        onClose={() => setConfirming(false)}
        title={chosen ? `Send to ${chosen.name}?` : ""}
        subtitle={
          chosen
            ? `${chosen.why} · ${chosen.open} waiting with them now${chosen.capacity ? `, max ${chosen.capacity}` : ""}`
            : undefined
        }
        size="sm"
        footer={
          <>
            <button className="button" type="button" onClick={() => setConfirming(false)}>
              Cancel
            </button>
            <button className="button button--primary" type="button" onClick={send} disabled={pending}>
              {pending ? "Sending…" : "Confirm and send"}
            </button>
          </>
        }
      >
        <p className="send-on__explain">
          It leaves your queue and goes to theirs, with your name and this note. Nothing is
          decided by sending it.
        </p>
        <label className="field">
          <span className="field__label">Note for them (optional)</span>
          <textarea
            className="field__input field__input--area"
            rows={3}
            maxLength={300}
            value={note}
            placeholder="Why it fits them, what to look at"
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
        {error && <p className="notice notice--gap">{error}</p>}
      </Overlay>
    </div>
  );
}
