/* Checking one document with its issuer, in a box over the page.
 *
 * The portal does the checking by itself: it reads the QR code on the document and
 * looks the ID up on the issuer's site wherever the site allows (src/verification/).
 * A student is never asked to scan a code or search a site. The box opens only for a
 * document the portal could not check that way, and asks for the one thing no system
 * can fetch - a badge or share link the issuer sent to the student alone - which the
 * server opens, only on the issuer's own domains.
 *
 * Where there is no such link the student says why, picking from a short list. A
 * reason is always enough to send (design rules §2, rule 7), it travels with the
 * document so the reviewer reads it beside the page (rule 8), and no word here is a
 * verdict on the document (rule 2). The button sits on the document's own card since
 * 6 October 2026, because the link box inside "All details" was one students never
 * opened.
 */

import { useEffect, useState } from "react";
import { ApiError, notCheckedReasons } from "../api/client";
import type { ExtractionResult, NotCheckedEntry, NotCheckedReasons } from "../api/types";
import { documentTypeLabel } from "../plain";
import { Overlay } from "./Overlay";
import { reasonIsComplete, waitsForCheck } from "./verifyKit";
import "./VerifyDocument.css";

/* One reason, picked from the server's list, with words where the student wants
   them - and required for "Something else". Used in the Verify box and in the box
   a send opens. */
export function ReasonPicker({
  offered,
  value,
  onChange,
}: {
  offered: NotCheckedReasons;
  value: NotCheckedEntry;
  onChange: (next: NotCheckedEntry) => void;
}) {
  const isOther = value.reason === offered.other;
  return (
    <div className="verify__reason">
      <label className="field">
        <span className="field__label">Why it cannot be checked</span>
        <select
          className="field__input"
          value={value.reason}
          onChange={(event) => onChange({ ...value, reason: event.target.value })}
        >
          <option value="">Pick a reason</option>
          {offered.reasons.map((item) => (
            <option key={item.code} value={item.code}>
              {item.text}
            </option>
          ))}
        </select>
      </label>
      {value.reason && (
        <label className="field">
          <span className="field__label">
            {isOther ? "Say what happened" : "Anything to add (you can leave this empty)"}
          </span>
          <input
            className="field__input"
            type="text"
            maxLength={offered.max_detail_chars}
            value={value.detail}
            placeholder={isOther ? "For example: the college gave it on paper only" : ""}
            onChange={(event) => onChange({ ...value, detail: event.target.value })}
          />
        </label>
      )}
    </div>
  );
}

export function VerifyDocument({
  reading,
  checking = false,
  label,
  entry,
  onLink,
  onReason,
  onClose,
}: {
  reading: ExtractionResult;
  /* True while every automatic check is being run again, which is what pressing
     Verify does first. */
  checking?: boolean;
  /* The checklist row it was uploaded on, in the student's words. */
  label?: string;
  entry?: NotCheckedEntry;
  /* Opens the link on the server; resolves once the card holds the new reading. */
  onLink: (url: string) => Promise<void>;
  onReason: (entry: NotCheckedEntry | null) => void;
  onClose: () => void;
}) {
  const verification = reading.verification;
  const [link, setLink] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [offered, setOffered] = useState<NotCheckedReasons | null>(null);
  const [reason, setReason] = useState<NotCheckedEntry>(entry ?? { reason: "", detail: "" });
  /* Set once a link has been tried here. Before that the server's lines describe the
     document in general ("no public website to check this on"), which reads as the
     opposite of the box's own question. */
  const [tried, setTried] = useState(false);
  const waiting = waitsForCheck(reading);

  useEffect(() => {
    let live = true;
    notCheckedReasons()
      .then((list) => {
        if (live) setOffered(list);
      })
      .catch(() => {
        /* Without the list the link still works; the reasons wait for a reload. */
      });
    return () => {
      live = false;
    };
  }, []);

  async function check(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    if (!link.trim()) return;
    setBusy(true);
    setFailure(null);
    try {
      await onLink(link.trim());
      setLink("");
      setTried(true);
    } catch (cause) {
      setFailure(cause instanceof ApiError ? cause.message : "That link could not be opened.");
    } finally {
      setBusy(false);
    }
  }

  const title = `${documentTypeLabel(reading.document_type)}${
    verification?.issuer ? ` from ${verification.issuer}` : ""
  }`;

  return (
    <Overlay
      open
      onClose={onClose}
      title="Check it on the issuer's site"
      subtitle={label ? `${title} - uploaded for: ${label}` : title}
      size="md"
      footer={
        <button className="button button--quiet" type="button" onClick={onClose}>
          Close
        </button>
      }
    >
      <div className="verify">
        {checking ? (
          <div className="verify__done" role="status">
            <p className="verify__done-title">⏳ Checking with the issuer…</p>
            <p>
              Reading the QR code, looking the ID up and opening the issuer&rsquo;s page.
              On a site the portal has not used before it first finds where the number
              goes and types it in, which can take a minute.
            </p>
          </div>
        ) : !waiting ? (
          <div className="verify__done" role="status">
            <p className="verify__done-title">✅ Opened on the issuer&rsquo;s site</p>
            <p>Your Head of Department sees the page it opened, beside your document.</p>
          </div>
        ) : (
          <>
            <p className="verify__lead">
              The portal reads the QR code on your document and checks its ID with the
              issuer by itself, wherever the issuer&rsquo;s site allows. It could not
              check this one that way.
            </p>
            <p className="verify__ask">
              Did the issuer give you a <b>badge or share link</b> - on Credly, Oracle,
              Microsoft Learn, Accredible, or in their email? Paste it here.
            </p>
            <form className="verify__give" onSubmit={check}>
              <label className="field">
                <span className="field__label">Badge or share link</span>
                <input
                  className="field__input"
                  type="url"
                  inputMode="url"
                  placeholder="https://"
                  value={link}
                  onChange={(event) => setLink(event.target.value)}
                  disabled={busy}
                />
              </label>
              <button
                className="button button--primary"
                type="submit"
                disabled={busy || !link.trim()}
              >
                {busy ? "Opening it…" : "Check it"}
              </button>
            </form>
            {failure && <p className="notice notice--gap">{failure}</p>}
            {/* What the server made of the link just tried, in its own words. */}
            {tried && verification && verification.lines.length > 0 && (
              <ul className="verify__lines">
                {verification.lines.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            )}

            <div className="verify__cannot">
              <p className="verify__cannot-title">Can&rsquo;t check it?</p>
              {offered ? (
                <>
                  <ReasonPicker offered={offered} value={reason} onChange={setReason} />
                  <div className="actions">
                    <button
                      className="button"
                      type="button"
                      disabled={!reasonIsComplete(offered, reason)}
                      onClick={() => {
                        onReason({ reason: reason.reason, detail: reason.detail.trim() });
                        onClose();
                      }}
                    >
                      Save this reason
                    </button>
                    {entry && (
                      <button
                        className="button button--quiet"
                        type="button"
                        onClick={() => {
                          onReason(null);
                          setReason({ reason: "", detail: "" });
                        }}
                      >
                        Remove the reason
                      </button>
                    )}
                  </div>
                </>
              ) : (
                <p className="fineprint">The reasons are loading…</p>
              )}
            </div>
          </>
        )}
      </div>
    </Overlay>
  );
}
