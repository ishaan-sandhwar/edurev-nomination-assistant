/* The box a send opens when a document could be checked on the issuer's site and
 * has been neither checked nor explained.
 *
 * One row per document, each with its own way on: Verify, which opens the same box
 * the document's card opens, or a reason picked right here. The send goes once every
 * row is settled one way or the other - and a reason is always enough (design rules
 * §2, rule 7). The reasons travel with the send and are kept with the draft before
 * anything else is asked, so a second stop never asks for them again.
 */

import { useState } from "react";
import type { NeedsVerification, NotCheckedIn } from "../api/client";
import type { ExtractionResult, NotCheckedEntry } from "../api/types";
import { documentTypeLabel } from "../plain";
import { Overlay } from "./Overlay";
import { ReasonPicker, VerifyDocument } from "./VerifyDocument";
import { reasonIsComplete, waitsForCheck } from "./verifyKit";
import "./VerifyDocument.css";

export function SendCheck({
  ask,
  readings,
  onVerify,
  onSend,
  onCancel,
}: {
  ask: NeedsVerification;
  /* The draft's readings as the server holds them, refreshed after each Verify. */
  readings: ExtractionResult[];
  onVerify: (documentId: string, url: string) => Promise<void>;
  onSend: (reasons: NotCheckedIn[]) => Promise<void>;
  onCancel: () => void;
}) {
  const [reasons, setReasons] = useState<Record<string, NotCheckedEntry>>({});
  const [verifying, setVerifying] = useState<string | null>(null);
  const [rechecking, setRechecking] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  /* Verify runs every automatic check again first; the box then shows what that
     found, and asks for a badge link or a reason only if it is still not checked. */
  function verify(documentId: string): void {
    setVerifying(documentId);
    setRechecking(documentId);
    onVerify(documentId, "")
      .catch(() => {
        /* The box says what is still missing. */
      })
      .finally(() => setRechecking((current) => (current === documentId ? null : current)));
  }

  const readingOf = (documentId: string) =>
    readings.find((reading) => reading.document_id === documentId);
  // A document checked since the send stopped needs nothing more.
  const waiting = ask.documents.filter((document) => {
    const reading = readingOf(document.document_id);
    return reading ? waitsForCheck(reading) : true;
  });
  const settled = waiting.every((document) => {
    const given = reasons[document.document_id];
    return given !== undefined && reasonIsComplete(ask.reasons, given);
  });
  const checking = verifying ? readingOf(verifying) : undefined;

  async function send(): Promise<void> {
    setSending(true);
    try {
      await onSend(
        waiting.map((document) => ({
          document_id: document.document_id,
          reason: reasons[document.document_id].reason,
          detail: reasons[document.document_id].detail.trim(),
        })),
      );
    } finally {
      setSending(false);
    }
  }

  return (
    <>
      <Overlay
        open={!checking}
        onClose={onCancel}
        title="Check these documents before sending"
        subtitle={ask.message}
        size="md"
        footer={
          <>
            <button className="button button--quiet" type="button" onClick={onCancel}>
              Not now
            </button>
            <button
              className="button button--primary"
              type="button"
              disabled={!settled || sending}
              onClick={send}
            >
              {sending ? "Sending…" : "Send"}
            </button>
          </>
        }
      >
        <div className="sendcheck">
          {waiting.length === 0 && (
            <p className="verify__done-title">✅ Every document is checked. You can send it now.</p>
          )}
          {waiting.map((document) => {
            const reading = readingOf(document.document_id);
            const given = reasons[document.document_id] ?? { reason: "", detail: "" };
            return (
              <div key={document.document_id} className="sendcheck__row">
                <div className="sendcheck__head">
                  <span className="sendcheck__name">
                    {documentTypeLabel(document.document_type)}
                    {document.issuer ? ` from ${document.issuer}` : ""}
                  </span>
                  {reading && (
                    <button
                      className="button button--primary"
                      type="button"
                      onClick={() => verify(document.document_id)}
                    >
                      Verify
                    </button>
                  )}
                </div>
                <ReasonPicker
                  offered={ask.reasons}
                  value={given}
                  onChange={(next) =>
                    setReasons((prior) => ({ ...prior, [document.document_id]: next }))
                  }
                />
              </div>
            );
          })}
        </div>
      </Overlay>

      {checking && (
        <VerifyDocument
          key={checking.document_id}
          reading={checking}
          checking={rechecking === checking.document_id}
          entry={reasons[checking.document_id]}
          onLink={(url) => onVerify(checking.document_id, url)}
          onReason={(entry) =>
            setReasons((prior) => {
              const next = { ...prior };
              if (entry) next[checking.document_id] = entry;
              else delete next[checking.document_id];
              return next;
            })
          }
          onClose={() => setVerifying(null)}
        />
      )}
    </>
  );
}
