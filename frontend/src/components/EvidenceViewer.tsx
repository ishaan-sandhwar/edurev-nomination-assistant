/* The pages of a nomination, opened in place.
 *
 * Executive Candidate Dossier & Document Intelligence Viewer.
 * Renders extracted candidate photo, handwritten signature, digital fingerprint,
 * security tokens, and comprehensive categorized facts directly alongside the
 * original high-resolution document stream.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Overlay } from "./Overlay";
import { ApiError, listEvidence, openEvidence } from "../api/client";
import type { CandidateDossier, EvidenceDocument, ExtractionResult, Identity, VisualAssets } from "../api/types";
import { documentTypeLabel, fieldValue, fileName } from "../plain";
import "./EvidenceViewer.css";

/* Words of a name, lower-cased, without punctuation or honorifics. */
function nameWords(name: string): string[] {
  const honorifics = new Set(["mr", "mrs", "ms", "miss", "dr", "prof", "shri", "smt", "kumari"]);
  return name
    .toLowerCase()
    .replace(/[^\p{L}\s]/gu, " ")
    .split(/\s+/)
    .filter((word) => word && !honorifics.has(word));
}

/* The same person's name, written the same way or in another order or case.
   The shorter name must carry at least two words, all of them in the longer one:
   a first name alone ("Ishaan") is not enough to say two names are the same. */
function sameName(stated: string, printed: string): boolean {
  const left = nameWords(stated);
  const right = nameWords(printed);
  if (left.length === 0 || right.length === 0) return false;
  const [shorter, longer] = left.length <= right.length ? [left, right] : [right, left];
  if (shorter.length < 2) return false;
  const pool = new Set(longer);
  return shorter.every((word) => pool.has(word));
}

/* What a field shows when the page did not yield it. A made-up stand-in here
   ("Verified Organization", the student's own name) reads as a fact the system
   found, and a reviewer who trusts it skips the look it replaced. */
const NOT_READ = "Not read from the page";

function readableSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

interface EvidenceViewerProps {
  nominationId: string;
  readings?: ExtractionResult[];
  studentIdentity?: Identity | null;
}

export function EvidenceViewer({
  nominationId,
  readings,
  studentIdentity,
}: EvidenceViewerProps) {
  const [documents, setDocuments] = useState<EvidenceDocument[]>([]);
  const [note, setNote] = useState("");
  const [selected, setSelected] = useState<EvidenceDocument | null>(null);
  const [source, setSource] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedHash, setCopiedHash] = useState(false);
  const [activeTab, setActiveTab] = useState<string>("auto");
  /* The page itself opens in a box of its own, full size, rather than as a
     700px frame that made this column twice the length of the one beside it. */
  const [showPage, setShowPage] = useState(false);

  const objectUrl = useRef<string | null>(null);

  const release = useCallback(() => {
    if (objectUrl.current) {
      URL.revokeObjectURL(objectUrl.current);
      objectUrl.current = null;
    }
  }, []);

  const show = useCallback(
    async (item: EvidenceDocument, signal?: AbortSignal): Promise<void> => {
      setBusy(true);
      setError(null);
      try {
        const url = await openEvidence(nominationId, item.document_id, signal);
        if (signal?.aborted) {
          URL.revokeObjectURL(url);
          return;
        }
        release();
        objectUrl.current = url;
        setSource(url);
        setSelected(item);
      } catch (cause) {
        if (signal?.aborted) return;
        setError(cause instanceof ApiError ? cause.message : "That page could not be opened.");
      } finally {
        setBusy(false);
      }
    },
    [nominationId, release],
  );

  useEffect(() => {
    const controller = new AbortController();

    listEvidence(nominationId, controller.signal)
      .then((body) => {
        setDocuments(body.documents);
        setNote(body.note);
        setError(null);
        if (body.documents.length > 0) {
          return show(body.documents[0], controller.signal);
        }
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setError(cause instanceof ApiError ? cause.message : "The pages could not be listed.");
      });

    return () => {
      controller.abort();
      release();
    };
  }, [nominationId, release, show]);

  const copyToClipboard = (text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedHash(true);
    setTimeout(() => setCopiedHash(false), 2000);
  };

  if (error && documents.length === 0) {
    return (
      <section className="panel">
        <h2 className="panel__title">Pages</h2>
        <p className="notice notice--gap">{error}</p>
      </section>
    );
  }

  return (
    <section className="panel evidence-panel">
      <header className="panel__head evidence-panel__head">
        <div className="evidence-panel__title-group">
          <div className="evidence-panel__icon">📄</div>
          <div>
            <h2 className="panel__title">Documents</h2>
            <span className="evidence-panel__subtitle">
              The pages attached, with the photo, signature and details found on them
            </span>
          </div>
        </div>
        {documents.length > 0 && (
          <span className="chip chip--met">
            {documents.length} {documents.length === 1 ? "document" : "documents"} held
          </span>
        )}
      </header>

      {documents.length === 0 ? (
        <p className="readout__empty">{note || "No pages are held for this nomination."}</p>
      ) : (
        <>
          {!(documents.length === 1 && selected) && (
            <ul className="viewer__tabs">
              {documents.map((item) => (
                <li key={item.document_id}>
                  <button
                    type="button"
                    className={`viewer__tab ${
                      selected?.document_id === item.document_id ? "viewer__tab--on" : ""
                    }`}
                    onClick={() => show(item)}
                    disabled={busy}
                  >
                    <span className="viewer__tab-label">{fileName(item.label, readings)}</span>
                    <span className="viewer__tab-size">{readableSize(item.size)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}

          {error && <p className="notice notice--gap">{error}</p>}

          {!selected && !busy && (
            <p className="readout__empty">
              Choose a page to read it here. Nothing needs downloading.
            </p>
          )}

          {busy && !source && <p className="readout__empty">Opening…</p>}

          {selected && (
            (() => {
              const activeReading = readings?.find(
                (r) => r.document_id === selected.document_id || r.source_label === selected.label,
              );
              const activeFields = activeReading?.fields ?? selected.fields ?? [];
              const activeDocType = activeReading?.document_type || selected.document_type;
              const dossier: CandidateDossier = activeReading?.dossier || selected.dossier || {};
              const visuals: VisualAssets = activeReading?.visual_assets || selected.visual_assets || {};

              const studentName = studentIdentity?.full_name || studentIdentity?.display_name || "";
              const candidateName = dossier.identity?.full_name ||
                activeFields.find((f) => f.name === "holder_name")?.value || "";

              const nameMatchesStudent = sameName(studentName, candidateName);

              const isCert = activeDocType === "mooc_certificate" || Boolean(activeFields.find((f) => f.name === "verification_id" || f.name === "organization_tier" || f.name === "role"));
              const isPub = activeDocType === "publication";
              const hasExam = Boolean(dossier.examination?.exam_title || dossier.examination?.paper || activeDocType === "admit_card" || activeDocType === "application_form" || activeDocType === "score_card");
              const hasAcademic = Boolean(dossier.academic?.degree || dossier.academic?.institution);
              const hasPayment = Boolean(dossier.payment?.fee_amount || dossier.payment?.transaction_ref);

              const defaultTab = isCert ? "cert" : isPub ? "pub" : hasExam ? "exam" : hasAcademic ? "academic" : "attributes";
              const currentTab = activeTab && activeTab !== "auto" ? activeTab : defaultTab;

              const hasVisualsOrDossier = Boolean(
                visuals.candidate_photo ||
                visuals.candidate_signature ||
                dossier.security?.digital_fingerprint ||
                dossier.identity?.full_name ||
                (hasExam && dossier.examination?.paper) ||
                isCert
              );

              return (
                <div className="dossier-root" aria-label="Details found on this page">
                  {/* Top Intelligence Banner */}
                  <div className="dossier-banner">
                    <div className="dossier-banner__left">
                      <span className="dossier-banner__pulse"></span>
                      <span className="dossier-banner__tag">DETAILS FOUND ON THIS PAGE</span>
                      {activeDocType && (
                        <span className="dossier-banner__doctype">
                          {documentTypeLabel(activeDocType).toUpperCase()}
                        </span>
                      )}
                    </div>
                    <div className="dossier-banner__right">
                      {dossier.security?.digital_fingerprint ? (
                        <span className="dossier-banner__sec-pill">
                          Security code printed · not checked
                        </span>
                      ) : (
                        <span className="dossier-banner__sec-pill">
                          ✓ Read
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Candidate Visual & Identity Hero */}
                  {hasVisualsOrDossier ? (
                    <div className="dossier-hero">
                      {/* Left: Candidate Photo Frame */}
                      <div className="dossier-photo-col">
                        {visuals.candidate_photo ? (
                          <div className="dossier-photo-card">
                            <img
                              src={visuals.candidate_photo}
                              alt="Photo found on the document"
                              className="dossier-photo-img"
                            />
                            <span className="dossier-photo-badge">Photo on this document</span>
                          </div>
                        ) : (
                          <div className="dossier-photo-card dossier-photo-card--placeholder">
                            <span className="dossier-photo-avatar">👤</span>
                            <span className="dossier-photo-badge">No photo read</span>
                          </div>
                        )}

                        {/* Candidate Handwritten Signature Box */}
                        {visuals.candidate_signature && (
                          <div className="dossier-signature-card">
                            <div className="dossier-signature-header">
                              <span className="dossier-signature-title">Handwritten Signature</span>
                              <span className="dossier-signature-status">✓ Found</span>
                            </div>
                            <div className="dossier-signature-box">
                              <img
                                src={visuals.candidate_signature}
                                alt="Signature found on the document"
                                className="dossier-signature-img"
                              />
                            </div>
                            {dossier.security?.e_signature && (
                              <span className="dossier-signature-esig">
                                e-Sign: <b>{dossier.security.e_signature}</b>
                              </span>
                            )}
                          </div>
                        )}
                      </div>

                      {/* Right: Candidate Key Demographics & Identifiers */}
                      <div className="dossier-info-col">
                        <div className="dossier-header-group">
                          <div className="dossier-name-row">
                            <h3 className="dossier-candidate-name">
                              {candidateName || "Candidate Document"}
                            </h3>
                            {nameMatchesStudent && (
                              <span
                                className="dossier-verified-badge"
                                title="The name read off this page is the name stated on the nomination"
                              >
                                ✓ Same name as the nomination
                              </span>
                            )}
                          </div>
                          {(dossier.academic?.degree || dossier.academic?.institution) && (
                            <p className="dossier-candidate-sub">
                              {[dossier.academic?.degree, dossier.academic?.institution]
                                .filter(Boolean)
                                .join(" • ")}
                            </p>
                          )}
                        </div>

                        {/* Core Demographics Chips */}
                        <div className="dossier-chips-row">
                          {dossier.identity?.dob && (
                            <div className="dossier-chip-item">
                              <span className="dossier-chip-label">DOB</span>
                              <strong className="dossier-chip-val">{dossier.identity.dob}</strong>
                            </div>
                          )}
                          {dossier.identity?.gender && (
                            <div className="dossier-chip-item">
                              <span className="dossier-chip-label">Gender</span>
                              <strong className="dossier-chip-val">{dossier.identity.gender}</strong>
                            </div>
                          )}
                          {dossier.identity?.category && (
                            <div className="dossier-chip-item">
                              <span className="dossier-chip-label">Category</span>
                              <strong className="dossier-chip-val dossier-chip-val--highlight">
                                {dossier.identity.category}
                              </strong>
                            </div>
                          )}
                          {dossier.identity?.nationality && (
                            <div className="dossier-chip-item">
                              <span className="dossier-chip-label">Nationality</span>
                              <strong className="dossier-chip-val">{dossier.identity.nationality}</strong>
                            </div>
                          )}
                          {dossier.security?.enrollment_id && (
                            <div className="dossier-chip-item">
                              <span className="dossier-chip-label">Enrollment / Barcode</span>
                              <strong className="dossier-chip-val dossier-mono">
                                {dossier.security.enrollment_id}
                              </strong>
                            </div>
                          )}
                          {dossier.security?.zone_code && (
                            <div className="dossier-chip-item">
                              <span className="dossier-chip-label">Zone Code</span>
                              <strong className="dossier-chip-val dossier-mono">
                                {dossier.security.zone_code}
                              </strong>
                            </div>
                          )}
                        </div>

                        {/* Contact & Parent Info */}
                        <div className="dossier-contact-grid">
                          {dossier.identity?.email && (
                            <div className="dossier-contact-item">
                              <span className="dossier-contact-icon">✉</span>
                              <span className="dossier-contact-text">{dossier.identity.email}</span>
                            </div>
                          )}
                          {dossier.identity?.mobile && (
                            <div className="dossier-contact-item">
                              <span className="dossier-contact-icon">📱</span>
                              <span className="dossier-contact-text">{dossier.identity.mobile} (Candidate)</span>
                            </div>
                          )}
                          {dossier.identity?.parent_name && (
                            <div className="dossier-contact-item">
                              <span className="dossier-contact-icon">👨‍👦</span>
                              <span className="dossier-contact-text">
                                {dossier.identity.parent_name} {dossier.identity.parent_mobile ? `(${dossier.identity.parent_mobile})` : ""}
                              </span>
                            </div>
                          )}
                          {dossier.identity?.address && (
                            <div className="dossier-contact-item dossier-contact-item--full">
                              <span className="dossier-contact-icon">📍</span>
                              <span className="dossier-contact-text">{dossier.identity.address}</span>
                            </div>
                          )}
                        </div>

                        {/* Digital Fingerprint Cryptographic Token Strip */}
                        {dossier.security?.digital_fingerprint && (
                          <div className="dossier-fingerprint-strip">
                            <div className="dossier-fingerprint-info">
                              <span className="dossier-fingerprint-title">
                                Security code as printed (read, not checked)
                              </span>
                              <code className="dossier-fingerprint-hash">
                                {dossier.security.digital_fingerprint}
                              </code>
                            </div>
                            <button
                              type="button"
                              className="dossier-copy-btn"
                              onClick={() => copyToClipboard(dossier.security?.digital_fingerprint || "")}
                              title="Copy the code"
                            >
                              {copiedHash ? "✓ Copied" : "Copy"}
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  ) : null}

                  {/* Deep Categorized Document Fact Tabs */}
                  <div className="dossier-tabs-wrap">
                    <nav className="dossier-nav-tabs">
                      {isCert && (
                        <button
                          type="button"
                          className={`dossier-nav-btn ${currentTab === "cert" ? "dossier-nav-btn--active" : ""}`}
                          onClick={() => setActiveTab("cert")}
                        >
                          📜 Certification & Credentials
                        </button>
                      )}
                      {hasExam && (
                        <button
                          type="button"
                          className={`dossier-nav-btn ${currentTab === "exam" ? "dossier-nav-btn--active" : ""}`}
                          onClick={() => setActiveTab("exam")}
                        >
                          🎯 Examination & Test Centers
                        </button>
                      )}
                      {hasAcademic && (
                        <button
                          type="button"
                          className={`dossier-nav-btn ${currentTab === "academic" ? "dossier-nav-btn--active" : ""}`}
                          onClick={() => setActiveTab("academic")}
                        >
                          🎓 Academic Profile & LPU
                        </button>
                      )}
                      {hasPayment && (
                        <button
                          type="button"
                          className={`dossier-nav-btn ${currentTab === "payment" ? "dossier-nav-btn--active" : ""}`}
                          onClick={() => setActiveTab("payment")}
                        >
                          💳 Fee & Transaction
                        </button>
                      )}
                      <button
                        type="button"
                        className={`dossier-nav-btn ${currentTab === "attributes" ? "dossier-nav-btn--active" : ""}`}
                        onClick={() => setActiveTab("attributes")}
                      >
                        📋 Extracted Attributes ({activeFields.length})
                      </button>
                    </nav>

                    <div className="dossier-tab-content">
                      {currentTab === "cert" && (
                        <div className="dossier-tab-pane">
                          <div className="dossier-pane-grid">
                            <div className="dossier-metric-card dossier-metric-card--accent">
                              <span className="dossier-metric-label">Certification / Course Title</span>
                              <strong className="dossier-metric-val">
                                {activeFields.find((f) => f.name === "role")?.value || NOT_READ}
                              </strong>
                            </div>
                            <div className="dossier-metric-card">
                              <span className="dossier-metric-label">Issuing Authority / Organization</span>
                              <strong className="dossier-metric-val">
                                {activeFields.find((f) => f.name === "organization")?.value || NOT_READ}
                              </strong>
                            </div>
                            <div className="dossier-metric-card">
                              <span className="dossier-metric-label">Credential / Verification ID</span>
                              <strong className="dossier-metric-val dossier-mono">
                                {activeFields.find((f) => f.name === "verification_id")?.value || NOT_READ}
                              </strong>
                            </div>
                            <div className="dossier-metric-card">
                              <span className="dossier-metric-label">Candidate Name</span>
                              <strong className="dossier-metric-val">
                                {candidateName || NOT_READ}
                              </strong>
                            </div>
                            {activeFields.find((f) => f.name === "organization_tier")?.value && (
                              <div className="dossier-metric-card">
                                <span className="dossier-metric-label">Kind of issuer</span>
                                <strong className="dossier-metric-val dossier-text-green">
                                  {fieldValue(
                                    "organization_tier",
                                    activeFields.find((f) => f.name === "organization_tier")?.value,
                                  ).toUpperCase()}
                                </strong>
                              </div>
                            )}
                            {activeFields.find((f) => f.name === "duration_months")?.value && (
                              <div className="dossier-metric-card">
                                <span className="dossier-metric-label">Duration</span>
                                <strong className="dossier-metric-val">
                                  {activeFields.find((f) => f.name === "duration_months")?.value}
                                </strong>
                              </div>
                            )}
                          </div>
                        </div>
                      )}

                      {currentTab === "exam" && (
                        <div className="dossier-tab-pane">
                          <div className="dossier-pane-grid">
                            <div className="dossier-metric-card">
                              <span className="dossier-metric-label">Examination Name</span>
                              <strong className="dossier-metric-val">
                                {dossier.examination?.exam_title || NOT_READ}
                              </strong>
                            </div>
                            <div className="dossier-metric-card dossier-metric-card--accent">
                              <span className="dossier-metric-label">Appearing Paper / Subject</span>
                              <strong className="dossier-metric-val">
                                {dossier.examination?.paper || NOT_READ}
                              </strong>
                            </div>
                            <div className="dossier-metric-card">
                              <span className="dossier-metric-label">Organizing Body</span>
                              <strong className="dossier-metric-val">
                                {dossier.examination?.organizing_institute || NOT_READ}
                              </strong>
                            </div>
                            {dossier.examination?.zonal_office && (
                              <div className="dossier-metric-card">
                                <span className="dossier-metric-label">Zonal Office</span>
                                <strong className="dossier-metric-val">
                                  {dossier.examination.zonal_office}
                                </strong>
                              </div>
                            )}
                          </div>

                          {dossier.examination?.exam_cities && dossier.examination.exam_cities.length > 0 && (
                            <div className="dossier-cities-block">
                              <span className="dossier-cities-title">
                                Selected Examination Cities (Choices 1 to {dossier.examination.exam_cities.length}):
                              </span>
                              <div className="dossier-cities-grid">
                                {dossier.examination.exam_cities.map((city, idx) => (
                                  <div key={idx} className="dossier-city-pill">
                                    <span className="dossier-city-idx">Choice {idx + 1}</span>
                                    <span className="dossier-city-name">{city.replace(/City \d:\s*/, "")}</span>
                                  </div>
                                ))}
                              </div>
                            </div>
                          )}
                        </div>
                      )}

                      {currentTab === "academic" && (
                        <div className="dossier-tab-pane">
                          <div className="dossier-pane-grid">
                            {dossier.academic?.degree && (
                              <div className="dossier-metric-card dossier-metric-card--accent">
                                <span className="dossier-metric-label">Qualifying / Enrolled Degree</span>
                                <strong className="dossier-metric-val">
                                  {dossier.academic.degree}
                                </strong>
                              </div>
                            )}
                            {dossier.academic?.institution && (
                              <div className="dossier-metric-card">
                                <span className="dossier-metric-label">University / Institution</span>
                                <strong className="dossier-metric-val">
                                  {dossier.academic.institution}
                                </strong>
                              </div>
                            )}
                            {dossier.academic?.graduated_status && (
                              <div className="dossier-metric-card">
                                <span className="dossier-metric-label">Graduation Status</span>
                                <strong className="dossier-metric-val">
                                  {dossier.academic.graduated_status}
                                </strong>
                              </div>
                            )}
                          </div>
                        </div>
                      )}

                      {currentTab === "payment" && (
                        <div className="dossier-tab-pane">
                          <div className="dossier-pane-grid">
                            {dossier.payment?.fee_amount && (
                              <div className="dossier-metric-card dossier-metric-card--accent">
                                <span className="dossier-metric-label">Fee Amount Paid</span>
                                <strong className="dossier-metric-val dossier-text-brand">
                                  {dossier.payment.fee_amount}
                                </strong>
                              </div>
                            )}
                            {dossier.payment?.payment_mode && (
                              <div className="dossier-metric-card">
                                <span className="dossier-metric-label">Payment Mode</span>
                                <strong className="dossier-metric-val">
                                  {dossier.payment.payment_mode}
                                </strong>
                              </div>
                            )}
                            {dossier.payment?.transaction_ref && (
                              <div className="dossier-metric-card">
                                <span className="dossier-metric-label">Transaction Reference No.</span>
                                <strong className="dossier-metric-val dossier-mono">
                                  {dossier.payment.transaction_ref}
                                </strong>
                              </div>
                            )}
                            {dossier.payment?.transaction_date && (
                              <div className="dossier-metric-card">
                                <span className="dossier-metric-label">Transaction Timestamp</span>
                                <strong className="dossier-metric-val">
                                  {dossier.payment.transaction_date}
                                </strong>
                              </div>
                            )}
                          </div>
                        </div>
                      )}

                      {currentTab === "attributes" && (
                        <div className="dossier-tab-pane">
                          <div className="dossier-attributes-grid">
                            {activeFields.map((field) => (
                              <div key={field.name} className="dossier-attr-item">
                                <span className="dossier-attr-key">{field.label || field.name.replace(/_/g, " ")}</span>
                                <strong className="dossier-attr-val">{field.value}</strong>
                                {field.category && (
                                  <span className="dossier-attr-cat">{field.category}</span>
                                )}
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              );
            })()
          )}

          {/* The page as uploaded: one click away, in a box that can use the
              whole screen. */}
          {selected && source && (
            <div className="viewer__open">
              <button className="button" type="button" onClick={() => setShowPage(true)}>
                View the page as uploaded
              </button>
              <span className="viewer__open-name">
                {fileName(selected.label, readings)}
                {selected.media_type === "application/pdf" ? ", PDF" : ", image"}
              </span>
            </div>
          )}
          {selected && source && (
            <Overlay
              open={showPage}
              onClose={() => setShowPage(false)}
              title={fileName(selected.label, readings)}
              subtitle="Shown exactly as it was uploaded"
              size="xl"
            >
              <figure className={`viewer__frame viewer__frame--full ${busy ? "viewer__frame--busy" : ""}`}>
                {selected.media_type === "application/pdf" ? (
                  <iframe
                    title={fileName(selected.label, readings)}
                    src={`${source}#navpanes=0&view=FitH`}
                    className="viewer__page"
                  />
                ) : (
                  <img alt={fileName(selected.label, readings)} src={source} className="viewer__page viewer__page--img" />
                )}
              </figure>
            </Overlay>
          )}
        </>
      )}
    </section>
  );
}
