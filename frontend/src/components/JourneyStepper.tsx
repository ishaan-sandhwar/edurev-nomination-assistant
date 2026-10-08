import type { HistoryEntry, Stage } from "../api/types";
import "./JourneyStepper.css";

interface StepperProps {
  stage: Stage;
  stageLabel: string;
  /* The nomination's moves, newest last. Used only to say which desk rejected it. */
  history?: HistoryEntry[];
}

interface StepDef {
  key: "draft" | "committee" | "incharge" | "settled";
  label: string;
  role: string;
  icon: string;
  desc: string;
}

/* Who does what, in the words a student uses. The last step happens in UMS,
   outside this portal, so it is named as what happens there - never as done. */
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
  {
    key: "settled",
    label: "Applies it",
    role: "Examination / Attendance",
    icon: "4",
    desc: "Grade or attendance changed in UMS",
  },
];

const COMMITTEE_STEP = 1;
const INCHARGE_STEP = 2;
const BENEFIT_STEP = 3;

/* Which desk moved the nomination into "rejected": the Committee can reject
   before the Incharge ever sees it, and the stepper must not put that on the
   Incharge's step. Read off the move itself, never guessed from the stage. */
function rejectingStep(history: HistoryEntry[] | undefined): number {
  const move = [...(history ?? [])].reverse().find((entry) => entry.to_stage === "rejected");
  return move?.from_stage === "committee_review" ? COMMITTEE_STEP : INCHARGE_STEP;
}

export function JourneyStepper({ stage, stageLabel, history }: StepperProps) {
  // Determine current step index
  let activeIndex = 0;
  let isRejected = false;
  let isReturned = false;
  const isAccepted = stage === "accepted";

  if (stage === "committee_review") {
    activeIndex = COMMITTEE_STEP;
  } else if (stage === "incharge_review") {
    activeIndex = INCHARGE_STEP;
  } else if (isAccepted) {
    activeIndex = BENEFIT_STEP;
  } else if (stage === "rejected") {
    activeIndex = rejectingStep(history);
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

  const rejectedBy = activeIndex === COMMITTEE_STEP ? "the Standing Committee" : "the Category Incharge";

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
          /* The last step happens in UMS, outside this system, so it is never
             marked done here: an accepted nomination has it as the next step. */
          const isCompleted = idx < activeIndex;
          const isCurrent = idx === activeIndex;
          const desc =
            idx === BENEFIT_STEP && isAccepted
              ? "Next: Examination / Attendance applies it in UMS"
              : step.desc;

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
                <div className="journey-step__desc">{desc}</div>
              </div>
            </div>
          );
        })}
      </div>

      {(isReturned || isRejected) && (
        <div className={`journey-stepper__alert ${isReturned ? "journey-stepper__alert--warn" : "journey-stepper__alert--reject"}`}>
          <span>{isReturned ? "Sent back to you for changes" : `Not accepted by ${rejectedBy}`}</span>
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
