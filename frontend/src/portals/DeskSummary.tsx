/* The nomination at a glance: the tall column in the middle of the reviewer's
 * desk, over the list it was opened from (3 December 2026).
 *
 * What a reviewer needs before deciding where to look: whose nomination it is and
 * what it claims, where it stands, and for each page whether it was opened on its
 * issuer's site and carries the nomination's name. Little else is in it, on
 * purpose - "less content means less messy" - and every row opens the card that
 * holds the rest, on the side its arrow points to. The way to the next one sits
 * at its head and the moves this desk may make at its foot, so a nomination is
 * read and decided without leaving the column.
 *
 * Every line here is a fact about a page or a comparison of two values, in the
 * words the cards use. None of them says a page is false, none is attached to the
 * student rather than to a page, and nothing here moves the nomination: each move
 * at the foot opens its own box, where it is confirmed (design rules §2, rules 1,
 * 2, 6 and 8).
 */

import type { CSSProperties, ReactNode } from "react";
import type {
  ExtractionResult,
  NominationDetail,
  PrepareResponse,
  WorkflowAction,
} from "../api/types";
import { InfoButton } from "../components/InfoButton";
import { alertsIn } from "../components/alertKit";
import { readMeter } from "../components/packetKit";
import { OTHER_DOCUMENT } from "../extraDocument";
import { documentTypeLabel, spokenCategory } from "../plain";
import { MOVE_LABEL } from "./decisionKit";
import type { ReviewRole } from "./decisionKit";
import {
  type Line,
  type PanelKey,
  type Side,
  type Travel,
  alertLine,
  captureFor,
  doneCount,
  earlierLine,
  historyLine,
  issuerLine,
  nameLine,
  cardId,
  pageKey,
  recordLine,
  wordsPreview,
} from "./deskKit";
import { StageBadge } from "./Shared";
import { pileOf, standingOf, timeLeft } from "./worklistKit";

/* Where the open nomination is along the rows being worked through. */
export interface Place {
  at: number;
  of: number;
  previous: boolean;
  next: boolean;
}

/* How each move is drawn: the one that moves it on is the column's one primary
   action, the one that ends it is marked as that, the rest are plain. */
const MOVE_CLASS: Partial<Record<WorkflowAction, string>> = {
  approve: "button--primary",
  reject: "button--reject",
};

interface DeskSummaryProps {
  open: NominationDetail;
  role: ReviewRole;
  /* The CGPA and attendance the student stated, as the ledger wrote them. */
  cgpa?: string;
  attendance?: string;
  /* This desk may send it on to another Head of Department. */
  canSend: boolean;
  /* The open cards and the side each is on, so a row shows its card is open and
     points to it. */
  placed: ReadonlyMap<PanelKey, Side>;
  /* Where a row's card would open now, for the rows whose cards are closed. */
  whereNext: (key: PanelKey) => Side;
  /* Cards beside the column, or sheets: the rows say which they open. */
  inline: boolean;
  travel: Travel;
  onPanel: (key: PanelKey) => void;
  /* Null when there is nowhere to step to. */
  place: Place | null;
  onStep: (way: "previous" | "next") => void;
  onClose: () => void;
  moves: WorkflowAction[];
  onMove: (action: WorkflowAction) => void;
  /* Something that went wrong for this desk, said where the reviewer is looking. */
  problem?: string | null;
  /* What the last move did, said over the foot of the column for a few seconds. */
  outcome?: ReactNode;
}

export function DeskSummary({
  open,
  role,
  cgpa,
  attendance,
  canSend,
  placed,
  whereNext,
  inline,
  travel,
  onPanel,
  place,
  onStep,
  onClose,
  moves,
  onMove,
  problem,
  outcome,
}: DeskSummaryProps) {
  const payload = open.payload as Partial<PrepareResponse> | undefined;
  const readings: ExtractionResult[] = payload?.evidence ?? [];
  const identity = open.identity;
  const named = identity?.is_supplied ?? false;
  const stated = named ? identity.full_name || identity.display_name : "";
  const captures = open.issuer_captures ?? [];

  /* The student's own photo, else one read off a page: the same rule as the card. */
  const photo =
    identity?.photo ||
    readings.find((item) => item.visual_assets?.candidate_photo)?.visual_assets?.candidate_photo;

  const points = open.verification_points ?? [];
  const done = doneCount(points, open.checks ?? {});
  const words = wordsPreview(payload?.description, payload?.note);
  const hasPacket = Array.isArray(payload?.packet?.supplied);
  const meter = hasPacket && payload?.packet ? readMeter(payload.packet) : null;
  const waiting = pileOf(open) === "todo" ? standingOf(open).text : "";
  const held = open.hold && !open.hold.ended ? timeLeft(open.hold.until) : "";

  /* The category is said once: a claim titled after its category needs no tag
     repeating it. */
  const category = spokenCategory(open.category);
  const claim = open.title || category;
  const tagged = !claim.toLowerCase().includes(category.toLowerCase());

  /* The first page that must not wait, for the line at the top. */
  const alerted = readings.filter((reading) => alertsIn([reading]).length > 0);
  const loudest = alerted.some((reading) => alertLine(reading)?.tone === "gap") ? "gap" : "unknown";

  const primary = moves.filter((action) => action === "approve");
  const rest = moves.filter((action) => action !== "approve");

  /* Every row presses the same way; only its card and words differ. */
  const row = (panel: PanelKey, icon: ReactNode, label: ReactNode, more: RowMore = {}) => (
    <Row
      panel={panel}
      icon={icon}
      label={label}
      on={placed.has(panel)}
      side={placed.get(panel) ?? whereNext(panel)}
      inline={inline}
      onPanel={onPanel}
      {...more}
    />
  );

  /* The groups arrive one after another when the column opens. */
  let order = 0;
  const arrives = () => ({ "--group": order++ }) as CSSProperties;

  return (
    <section className="desk-summary" aria-label="This nomination at a glance" tabIndex={-1}>
      <div className="desk-summary__bar">
        {place && (
          <div className="desk-summary__step" role="group" aria-label="Move between nominations">
            <button
              className="desk-summary__icon-button"
              type="button"
              onClick={() => onStep("previous")}
              disabled={!place.previous}
              aria-label="Previous nomination"
              title="Previous nomination"
            >
              <Chevron side="left" />
            </button>
            <span className="desk-summary__place">
              {place.at} of {place.of}
            </span>
            <button
              className="desk-summary__icon-button"
              type="button"
              onClick={() => onStep("next")}
              disabled={!place.next}
              aria-label="Next nomination"
              title="Next nomination"
            >
              <Chevron side="right" />
            </button>
          </div>
        )}
        <span className="desk-summary__waiting">{waiting}</span>
        <button
          className="desk-summary__icon-button"
          type="button"
          onClick={onClose}
          aria-label="Close"
          title="Back to the list"
        >
          <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
            <path d="M5 5l10 10M15 5L5 15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          </svg>
        </button>
      </div>

      {/* Keyed by the nomination, so the next one starts at its own top. */}
      <div className="desk-summary__body" key={open.id}>
        <div className="desk-summary__content" data-travel={travel}>
          {problem && <p className="notice notice--gap desk-summary__problem">{problem}</p>}

          <div className="desk-summary__intro">
            <header className="desk-summary__who">
              <span className="desk-summary__avatar" aria-hidden="true">
                {photo ? (
                  <img src={photo} alt="" />
                ) : (
                  (named ? identity.display_name : "?").slice(0, 1).toUpperCase()
                )}
              </span>
              <div className="desk-summary__names">
                <h2 className="desk-summary__name">
                  {named ? identity.display_name : "Name not given"}
                </h2>
                <p className="desk-summary__sub">
                  {[identity?.registration_number, identity?.programme]
                    .filter(Boolean)
                    .join(" · ") || "No registration number given"}
                </p>
              </div>
            </header>

            <p className="desk-summary__claim">{claim}</p>
            <div className="desk-summary__tags">
              {/* A hold past its deadline no longer waits for the student, whatever
                  the stage is called: the badge says what the list row says. */}
              <StageBadge
                stage={open.stage}
                label={open.hold?.ended ? "On hold - deadline passed" : open.stage_label}
              />
              {tagged && <span className="desk-summary__tag">{category}</span>}
            </div>

            {(cgpa || attendance) && (
              <p className="desk-summary__figures">
                {cgpa && (
                  <span>
                    <b>{cgpa}</b> CGPA
                  </span>
                )}
                {attendance && (
                  <span>
                    <b>{attendance}</b> attendance
                  </span>
                )}
              </p>
            )}

            <Notices
              open={open}
              role={role}
              held={held}
              hasPacket={hasPacket}
              alerted={alerted}
              loudest={loudest}
              onPanel={onPanel}
            />
          </div>

          {/* What the Committee granted is the line the Incharge acts on. */}
          {role === "incharge" && (open.granted || open.passed_by) && (
            <section className="desk-summary__group" aria-label="From the Committee" style={arrives()}>
              <h3 className="desk-summary__group-title">From the Committee</h3>
              {row("committee", <AwardIcon />, open.granted ? "Granted" : "Passed on", {
                lines: [
                  ...(open.granted
                    ? [{ sign: "🎓", text: open.granted.text, tone: "met" as const }]
                    : []),
                  ...(open.passed_by?.person
                    ? [
                        {
                          sign: "",
                          text: `by ${open.passed_by.person.name} · ${open.passed_by.person.designation}`,
                          tone: "pending" as const,
                        },
                      ]
                    : []),
                ],
              })}
            </section>
          )}

          <section className="desk-summary__group" aria-label="The student" style={arrives()}>
            <h3 className="desk-summary__group-title">The student</h3>
            {row("student", <PersonIcon />, "Name and record", {
              lines: [recordLine(identity, open.record_match)].filter((line) => line !== null),
            })}
            {row("checks", <ChecksIcon />, "To verify", {
              lines: [
                points.length === 0
                  ? { sign: "", text: "Nothing to tick on this one", tone: "pending" }
                  : {
                      sign: done === points.length ? "✅" : "",
                      text: `${done} of ${points.length} checked`,
                      tone: done === points.length ? "met" : "pending",
                    },
              ],
              meter: points.length > 0 ? done / points.length : undefined,
            })}
            {words && row("words", <WordsIcon />, "Student's note", { preview: words })}
            {row("history", <HistoryIcon />, "History", {
              lines: [{ sign: "", text: historyLine(open.history ?? []), tone: "pending" }],
            })}
          </section>

          <section className="desk-summary__group" aria-label="Documents" style={arrives()}>
            <h3 className="desk-summary__group-title">
              Documents
              {readings.length > 0 && (
                <span className="desk-summary__count">{readings.length}</span>
              )}
            </h3>
            {readings.map((reading) => {
              const capture = captureFor(reading, captures);
              const lines = [
                alertLine(reading),
                issuerLine(reading, captures, payload?.not_checked),
                nameLine(reading, stated, capture),
                earlierLine(reading.document_id, open.prior_claims),
              ].filter((line): line is Line => line !== null);
              return (
                <Row
                  key={reading.document_id || reading.source_label}
                  panel={pageKey(reading.document_id)}
                  icon={<PageIcon />}
                  label={documentTypeLabel(reading.document_type)}
                  sub={
                    reading.attached_for === OTHER_DOCUMENT
                      ? "added by the student"
                      : reading.verification?.issuer || undefined
                  }
                  lines={lines}
                  on={placed.has(pageKey(reading.document_id))}
                  side={placed.get(pageKey(reading.document_id)) ?? whereNext(pageKey(reading.document_id))}
                  inline={inline}
                  onPanel={onPanel}
                />
              );
            })}
            {readings.length === 0 &&
              row("pages", <PageIcon />, "Pages", {
                lines: [{ sign: "", text: "Open to see what was uploaded", tone: "pending" }],
              })}
            {meter &&
              row("packet", <PacketIcon />, "Checklist", {
                lines: [
                  meter.required.length === 0
                    ? { sign: "", text: "Nothing on it is a file", tone: "pending" }
                    : {
                        sign: meter.supplied.length === meter.required.length ? "✅" : "",
                        text: `${meter.supplied.length} of ${meter.required.length} uploaded`,
                        tone: meter.supplied.length === meter.required.length ? "met" : "pending",
                      },
                ],
                meter: meter.required.length > 0 ? meter.ratio : undefined,
              })}
          </section>

          {canSend && (
            <section className="desk-summary__group" aria-label="Pass it on" style={arrives()}>
              <h3 className="desk-summary__group-title">Pass it on</h3>
              {row("send", <SendIcon />, "Send to another Head of Department", {
                lines: [
                  {
                    sign: "",
                    text: "Keep it, or pass it to one who covers this subject",
                    tone: "pending",
                  },
                ],
              })}
            </section>
          )}

          <p className="desk-summary__ref">Ref {open.id}</p>
        </div>
      </div>

      {/* The moves this desk may make, always in view. Each opens the box where
          it is confirmed; none of them acts on a press. */}
      <div className="desk-summary__foot">
        {outcome}
        {moves.length > 0 && (
          <div className="desk-summary__moves">
            {primary.map((action) => (
              <MoveButton key={action} action={action} role={role} wide onMove={onMove} />
            ))}
            {rest.length > 0 && (
              <div className="desk-summary__moves-rest">
                {rest.map((action) => (
                  <MoveButton key={action} action={action} role={role} onMove={onMove} />
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

function MoveButton({
  action,
  role,
  wide = false,
  onMove,
}: {
  action: WorkflowAction;
  role: ReviewRole;
  wide?: boolean;
  onMove: (action: WorkflowAction) => void;
}) {
  return (
    <button
      className={`button desk-summary__move ${wide ? "desk-summary__move--wide" : ""} ${MOVE_CLASS[action] ?? ""}`}
      type="button"
      onClick={() => onMove(action)}
      aria-haspopup="dialog"
    >
      {MOVE_LABEL[action][role]}
    </button>
  );
}

/* What must be said before anything else: a hold and its deadline, why it came
   back or ended, a page to look at first, and why it reached this Head. */
function Notices({
  open,
  role,
  held,
  hasPacket,
  alerted,
  loudest,
  onPanel,
}: {
  open: NominationDetail;
  role: ReviewRole;
  held: string;
  hasPacket: boolean;
  alerted: ExtractionResult[];
  loudest: "gap" | "unknown";
  onPanel: (key: PanelKey) => void;
}) {
  const routing = open.routing;
  /* Not when it is simply with the student's own Head of Department: that says
     nothing they do not know (the ask of 5 October 2026). */
  const whyYou =
    role === "committee" && routing?.reason && routing.kind !== "own" && routing.kind !== "admin";
  const reasoned = open.reason && (open.stage === "returned" || open.stage === "rejected");
  const hold = open.stage === "on_hold" && open.hold ? open.hold : null;

  if (!hold && !reasoned && alerted.length === 0 && !whyYou && hasPacket) return null;

  return (
    <div className="desk-summary__notices">
      {alerted.length > 0 && (
        <button
          type="button"
          className="desk-notice desk-notice--button"
          data-tone={loudest}
          onClick={() => onPanel(pageKey(alerted[0].document_id))}
        >
          <span className="desk-notice__sign" aria-hidden="true">
            {loudest === "gap" ? "❗" : "⚠️"}
          </span>
          <span className="desk-notice__text">
            <strong>
              {alerted.length === 1 ? "One page" : `${alerted.length} pages`} to look at first
            </strong>
          </span>
          <span className="desk-notice__more">Open</span>
        </button>
      )}

      {/* A hold keeps the nomination here while the student adds what was asked.
          Past the deadline nothing moves on its own: it is this desk's again. */}
      {hold && (
        <div className="desk-notice" data-tone={hold.ended ? "gap" : "unknown"}>
          <span className="desk-notice__sign" aria-hidden="true">
            ⏸️
          </span>
          <span className="desk-notice__text">
            <strong>
              {hold.ended
                ? `The deadline passed on ${hold.until_label}. It is yours to decide again.`
                : `On hold until ${hold.until_label}${held ? ` (${held})` : ""}.`}
            </strong>
            <span className="desk-notice__detail">Asked for: {hold.asked}</span>
          </span>
        </div>
      )}

      {/* `reason` is the note on the latest move, an approval note included, so it
          is labelled by the stage it left the nomination in. */}
      {reasoned && (
        <div className="desk-notice" data-tone="unknown">
          <span className="desk-notice__sign" aria-hidden="true">
            {open.stage === "returned" ? "↩️" : "❌"}
          </span>
          <span className="desk-notice__text">
            <strong>{open.stage === "returned" ? "Returned for:" : "Rejected because:"}</strong>{" "}
            {open.reason}
          </span>
        </div>
      )}

      {/* Why this reached this Head of Department: about who reads first, never
          about the claim. One line; the "i" holds the whole of it. */}
      {whyYou && (
        <div className="desk-notice desk-notice--line" data-tone="pending">
          <span className="desk-notice__text">
            <strong>Why you:</strong> {routing?.reason}
          </span>
          <InfoButton
            title="Why this reached you"
            label="Why this reached you"
            text={[
              routing?.reason ?? "",
              routing?.statement ? `It fits your own note: ${routing.statement.summary}` : "",
            ]
              .filter(Boolean)
              .join("\n")}
          />
        </div>
      )}

      {!hasPacket && (
        <div className="desk-notice" data-tone="pending">
          <span className="desk-notice__text">
            Saved without a prepared evaluation, so there is little to show here. The decision
            is still yours to make.
          </span>
        </div>
      )}
    </div>
  );
}

interface RowMore {
  sub?: string;
  lines?: Line[];
  /* Done out of one, for a thin bar under the lines. */
  meter?: number;
  /* The first words of the student's own text. */
  preview?: string;
}

function Row({
  panel,
  icon,
  label,
  sub,
  lines = [],
  meter,
  preview,
  on,
  side,
  inline,
  onPanel,
}: RowMore & {
  panel: PanelKey;
  icon: ReactNode;
  label: ReactNode;
  on: boolean;
  /* The side its card is on, or would open on now. */
  side: Side;
  inline: boolean;
  onPanel: (key: PanelKey) => void;
}) {
  /* The arrow points where the card is or will appear; a sheet rises from the
     bottom on a narrow screen, so there every row points on, as rows do on a
     phone. */
  const towards: Side = inline ? side : "right";
  const full = meter !== undefined && meter >= 1;
  return (
    <button
      type="button"
      className="desk-row"
      data-towards={towards}
      data-on={on ? "" : undefined}
      aria-expanded={inline ? on : undefined}
      aria-controls={inline && on ? cardId(panel) : undefined}
      aria-haspopup={inline ? undefined : "dialog"}
      onClick={() => onPanel(panel)}
    >
      {towards === "left" && <RowArrow side="left" />}
      <span className="desk-row__icon" aria-hidden="true">
        {icon}
      </span>
      <span className="desk-row__body">
        <span className="desk-row__label">
          {label}
          {sub && <span className="desk-row__sub">{sub}</span>}
        </span>
        {lines.map((line) => (
          <span className="desk-row__line" data-tone={line.tone} key={line.text}>
            {line.sign && (
              <span className="desk-row__sign" aria-hidden="true">
                {line.sign}
              </span>
            )}
            <span>{line.text}</span>
          </span>
        ))}
        {preview && <span className="desk-row__preview">{preview}</span>}
        {meter !== undefined && (
          <span className="desk-row__meter" data-full={full ? "" : undefined} aria-hidden="true">
            <i style={{ transform: `scaleX(${Math.min(Math.max(meter, 0), 1)})` }} />
          </span>
        )}
      </span>
      {towards === "right" && <RowArrow side="right" />}
    </button>
  );
}

/* ------------------------------------------------------------------ icons
   Drawn here, one stroke weight, so every row's mark is of a piece. */

function Glyph({ children }: { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 20 20"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {children}
    </svg>
  );
}

function Chevron({ side }: { side: Side }) {
  return (
    <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
      <path
        d={side === "left" ? "M12 5l-5 5 5 5" : "M8 5l5 5-5 5"}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function RowArrow({ side }: { side: Side }) {
  return (
    <span className={`desk-row__arrow desk-row__arrow--${side}`} aria-hidden="true">
      <Chevron side={side} />
    </span>
  );
}

function PersonIcon() {
  return (
    <Glyph>
      <circle cx="10" cy="7" r="3.2" />
      <path d="M4 16.5c.9-3 3.2-4.5 6-4.5s5.1 1.5 6 4.5" />
    </Glyph>
  );
}

function ChecksIcon() {
  return (
    <Glyph>
      <path d="M3.8 6.2l1.6 1.6 2.9-2.9" />
      <path d="M11 6.4h5.2" />
      <path d="M3.8 12.8l1.6 1.6 2.9-2.9" />
      <path d="M11 13h5.2" />
    </Glyph>
  );
}

function WordsIcon() {
  return (
    <Glyph>
      <path d="M4.5 4.5h11a1 1 0 0 1 1 1v6.5a1 1 0 0 1-1 1H9.5L6 16v-3H4.5a1 1 0 0 1-1-1V5.5a1 1 0 0 1 1-1z" />
      <path d="M7 8h6M7 10.5h4" />
    </Glyph>
  );
}

function HistoryIcon() {
  return (
    <Glyph>
      <path d="M3.8 10a6.2 6.2 0 1 0 1.9-4.5" />
      <path d="M3.6 3.8v2.6h2.6" />
      <path d="M10 6.8v3.4l2.3 1.4" />
    </Glyph>
  );
}

function AwardIcon() {
  return (
    <Glyph>
      <circle cx="10" cy="7.8" r="4.2" />
      <path d="M7.6 11.3L6.6 17l3.4-1.9 3.4 1.9-1-5.7" />
    </Glyph>
  );
}

function PageIcon() {
  return (
    <Glyph>
      <path d="M5.8 3.2h5.6l3.8 3.8v9.8H5.8z" />
      <path d="M11.4 3.2V7h3.8" />
      <path d="M8 11h4.6M8 13.6h3.2" />
    </Glyph>
  );
}

function PacketIcon() {
  return (
    <Glyph>
      <path d="M7.4 4.6H5.6v12.2h8.8V4.6h-1.8" />
      <rect x="7.4" y="3.2" width="5.2" height="2.6" rx="0.8" />
      <path d="M8 10h4M8 12.8h4" />
    </Glyph>
  );
}

function SendIcon() {
  return (
    <Glyph>
      <path d="M3.5 10h11.5" />
      <path d="M11 5.8l4.2 4.2-4.2 4.2" />
    </Glyph>
  );
}
