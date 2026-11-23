import type { HistoryEntry, Stage } from "../api/types";
import "./JourneyStepper.css";

interface StepperProps {
  stage: Stage;
  stageLabel: string;
  /* The nomination's moves, newest last. Used only to say which desk rejected it. */
  history?: HistoryEntry[];
}

interface StepDef {
  key: "draft" | "committee" | "incharge";
  label: string;
  role: string;
  icon: string;
  desc: string;
}

/* Who does what, in the words a student uses. The steps end at the Category
   Incharge's decision: what Examination or Attendance then does in UMS is outside
   this portal, and the author found a step for it of no use (8 October 2026). */
const STEPS: StepDef[] = [
  {
    key: "draft",
    label: "Sends it",
    role: "You",
    icon: "1",
    desc: "Documents added and read",
  },
  {
    key: "committee",
    label: "Checks it",
    /* The desk, not the person at it: a Head of Department does the Committee's
       work, and the step is the Standing Committee's (the author's ask, 8 October
       2026). */
    role: "Standing Committee",
    icon: "2",
    desc: "Checks your record and documents",
  },
  {
    key: "incharge",
    label: "Decides",
    role: "Category Incharge",
    icon: "3",
    desc: "The final decision",
  },
];

const COMMITTEE_STEP = 1;
const INCHARGE_STEP = 2;

/* Which desk moved the nomination into "rejected": the Committee can reject
   before the Incharge ever sees it, and the stepper must not put that on the
   Incharge's step. Read off the move itself, never guessed from the stage.

   The entry's stage fields are labels for people ("With the Standing Committee"),
   so they never equal a stage's value. Until 23 November 2026 they were compared
   with one, matched nothing, and every rejection - the Committee's "Not
   recommend" included - was put on the Category Incharge. The action and the
   role are the server's own values, and the Committee rejecting from hold is
   caught too. Null when no rejection is in the history: then no desk is named. */
function rejectingStep(history: HistoryEntry[] | undefined): number | null {
  const move = [...(history ?? [])].reverse().find((entry) => entry.action === "reject");
  if (move?.actor_role === "committee") return COMMITTEE_STEP;
  if (move?.actor_role === "incharge") return INCHARGE_STEP;
  return null;
}

export function JourneyStepper({ stage, stageLabel, history }: StepperProps) {
  // Determine current step index
  let activeIndex = 0;
  let isRejected = false;
  let isReturned = false;
  let rejectedAt: number | null = null;
  const isAccepted = stage === "accepted";

  if (stage === "committee_review") {
    activeIndex = COMMITTEE_STEP;
  } else if (stage === "incharge_review") {
    activeIndex = INCHARGE_STEP;
  } else if (isAccepted) {
    /* Every step done: the Category Incharge has decided. */
    activeIndex = STEPS.length;
  } else if (stage === "rejected") {
    rejectedAt = rejectingStep(history);
    activeIndex = rejectedAt ?? INCHARGE_STEP;
    isRejected = true;
  } else if (stage === "returned") {
    activeIndex = 0;
    isReturned = true;
  } else if (stage === "on_hold") {
    /* Held at the Committee's step: it has not left that desk, it is waiting for
       the student to add what was asked. */
    activeIndex = COMMITTEE_STEP;
  } else {
    activeIndex = 0;
  }

  const rejectedBy =
    rejectedAt === COMMITTEE_STEP
      ? " by the Standing Committee"
      : rejectedAt === INCHARGE_STEP
        ? " by the Category Incharge"
        : "";

  return (
    <div className="journey-stepper">
      <div className="journey-stepper__header">
        <span className="journey-stepper__title">Approval steps</span>
        <span className="journey-stepper__status">
          Now: <strong>{stageLabel}</strong>
        </span>
      </div>

      <div className="journey-stepper__track">
        {STEPS.map((step, idx) => {
          const isCompleted = idx < activeIndex;
          const isCurrent = idx === activeIndex;

          return (
            <div
              key={step.key}
              className={`journey-step ${
                isCompleted
                  ? "journey-step--completed"
                  : isCurrent
                    ? "journey-step--current"
                    : "journey-step--future"
              }`}
            >
              <div className="journey-step__node">
                <div className="journey-step__indicator">
                  {isCompleted ? (
                    <span className="journey-step__check">✓</span>
                  ) : (
                    <span className="journey-step__icon">{step.icon}</span>
                  )}
                  {isCurrent && !isRejected && <span className="journey-step__pulse" />}
                </div>
                {idx < STEPS.length - 1 && <div className="journey-step__line" />}
              </div>

              <div className="journey-step__content">
                <div className="journey-step__role">{step.role}</div>
                <div className="journey-step__name">{step.label}</div>
                <div className="journey-step__desc">{step.desc}</div>
              </div>
            </div>
          );
        })}
      </div>

      {(isReturned || isRejected) && (
        <div className={`journey-stepper__alert ${isReturned ? "journey-stepper__alert--warn" : "journey-stepper__alert--reject"}`}>
          <span>{isReturned ? "Sent back to you for changes" : `Not accepted${rejectedBy}`}</span>
        </div>
      )}
      {stage === "on_hold" && (
        <div className="journey-stepper__alert journey-stepper__alert--warn">
          <span>On hold with the Head of Department, waiting for what was asked</span>
        </div>
      )}
    </div>
  );
}
