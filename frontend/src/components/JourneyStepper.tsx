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

const STEPS: StepDef[] = [
  {
    key: "draft",
    label: "Draft & Submission",
    role: "Student",
    icon: "🎓",
    desc: "Evidence attached & details read",
  },
  {
    key: "committee",
    label: "First Scrutiny",
    role: "Standing Committee",
    icon: "🏛️",
    desc: "Cross-checks record, attendance & eligibility",
  },
  {
    key: "incharge",
    label: "Final Ruling",
    role: "Category Incharge",
    icon: "⚖️",
    desc: "Authority decision for category domain",
  },
  {
    key: "settled",
    label: "UMS Benefit Applied",
    role: "Examination / Attendance",
    icon: "🏆",
    desc: "Academic transcript or bonus ledger updated",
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
  } else {
    activeIndex = 0;
  }

  const rejectedBy = activeIndex === COMMITTEE_STEP ? "the Standing Committee" : "the Category Incharge";

  return (
    <div className="journey-stepper">
      <div className="journey-stepper__header">
        <span className="journey-stepper__title">Official LPU Dual-Desk Approval Path</span>
        <span className="journey-stepper__status">
          Current State: <strong>{stageLabel}</strong>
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
              ? "Next: applied in UMS by Examination / Attendance · not visible to this system yet"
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
          <span>{isReturned ? "⚠️ Returned to student for remediation" : `❌ Rejected by ${rejectedBy}`}</span>
        </div>
      )}
    </div>
  );
}
