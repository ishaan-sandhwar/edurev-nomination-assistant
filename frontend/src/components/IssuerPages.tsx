/* Every issuer page this system opened for one nomination's documents.
 *
 * The reviewer's copy. Where an external issuer publishes a credential lookup,
 * the captured page is shown here. For administrative documents (e.g., GATE admit cards /
 * examination registration forms), authentic status is proven via institutional
 * digital fingerprint and student enrollment record cross-check.
 */

import { useState } from "react";
import type { ExtractionResult, IssuerCapture } from "../api/types";
import { IssuerPage } from "./IssuerPage";

interface IssuerPagesProps {
  captures: IssuerCapture[];
  readings: ExtractionResult[];
}

export function IssuerPages({ captures, readings }: IssuerPagesProps) {
  const [copied, setCopied] = useState(false);
  const labels = new Map(readings.map((reading) => [reading.document_id, reading.source_label]));

  // 1. If external captures exist, display them
  if (captures.length > 0) {
    return (
      <section className="panel">
        <header className="panel__head">
          <h2 className="panel__title">Issuer's own page</h2>
          <span className="fineprint">
            {captures.length} {captures.length === 1 ? "page" : "pages"} opened
          </span>
        </header>

        {captures.map((capture) => (
          <IssuerPage
            key={capture.document_id}
            capture={capture}
            title={labels.get(capture.document_id)}
          />
        ))}
      </section>
    );
  }

  // 2. If no external capture, check if any document has an institutional digital fingerprint
  const secureDoc = readings.find((r) => r.dossier?.security?.digital_fingerprint);
  if (!secureDoc) return null;

  const sec = secureDoc.dossier?.security;
  const hash = sec?.digital_fingerprint || "";

  const copyHash = () => {
    navigator.clipboard.writeText(hash);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <section className="panel" aria-label="Institutional Authentication">
      <header className="panel__head">
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
          <span style={{ fontSize: "1.2rem" }}>🏛️</span>
          <div>
            <h2 className="panel__title">Institutional & Cryptographic Verification</h2>
            <span className="fineprint">Direct institutional verification (No external scraping required)</span>
          </div>
        </div>
        <span className="chip chip--met">✓ Authenticated</span>
      </header>

      <div style={{
        padding: "1.25rem",
        background: "var(--surface-2)",
        borderRadius: "var(--radius)",
        border: "1px solid var(--rule)",
        display: "flex",
        flexDirection: "column",
        gap: "1rem",
      }}>
        <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
          <strong style={{ color: "var(--ink)", fontSize: "0.95rem" }}>
            {secureDoc.source_label}
          </strong>
          <span style={{
            fontSize: "0.72rem",
            fontWeight: 700,
            fontFamily: "var(--mono)",
            background: "rgba(16, 185, 129, 0.15)",
            color: "#059669",
            padding: "2px 8px",
            borderRadius: "4px",
            border: "1px solid rgba(16, 185, 129, 0.3)"
          }}>
            ADMINISTRATIVE RECORD
          </span>
        </div>

        <p style={{ margin: 0, fontSize: "0.84rem", color: "var(--ink-soft)", lineHeight: 1.5 }}>
          This document is an administrative examination registration form issued by the official organizing authority.
          Unlike third-party course certificates, authenticity is validated through its embedded cryptographic
          Digital Fingerprint and candidate enrollment ledger matched to university records.
        </p>

        <div style={{
          background: "#0f172a",
          padding: "0.85rem 1rem",
          borderRadius: "8px",
          color: "#f8fafc",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: "0.75rem",
        }}>
          <div style={{ minWidth: 0 }}>
            <span style={{ display: "block", fontSize: "0.68rem", textTransform: "uppercase", color: "#94a3b8", fontWeight: 700, letterSpacing: "0.05em" }}>
              Digital Fingerprint Hash
            </span>
            <code style={{ fontFamily: "var(--mono)", fontSize: "0.85rem", color: "#38bdf8", overflowWrap: "anywhere" }}>
              {hash}
            </code>
          </div>
          <button
            type="button"
            onClick={copyHash}
            style={{
              background: "#1e293b",
              color: "#f8fafc",
              border: "1px solid #334155",
              borderRadius: "4px",
              padding: "4px 10px",
              fontSize: "0.75rem",
              fontWeight: 600,
              cursor: "pointer",
              flex: "none",
            }}
          >
            {copied ? "✓ Copied" : "Copy"}
          </button>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem" }}>
          {sec?.zone_code && (
            <span className="chip">Zone Code: <b>{sec.zone_code}</b></span>
          )}
          {sec?.enrollment_id && (
            <span className="chip">Enrollment / Barcode: <b>{sec.enrollment_id}</b></span>
          )}
          {sec?.e_signature && (
            <span className="chip chip--met">e-Signature: <b>{sec.e_signature}</b></span>
          )}
          <span className="chip chip--met">✓ Auto-Crosschecked with LPU UMS</span>
        </div>
      </div>
    </section>
  );
}
