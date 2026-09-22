import type { Stage } from "../api/types";
import "./JourneyStepper.css";

interface StepperProps {
  stage: Stage;
  stageLabel: string;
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
    desc: "Evidence attached & biometrics extracted",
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

export function JourneyStepper({ stage, stageLabel }: StepperProps) {
  // Determine current step index
  let activeIndex = 0;
  let isRejected = false;
  let isReturned = false;

  if (stage === "committee_review") {
    activeIndex = 1;
  } else if (stage === "incharge_review") {
    activeIndex = 2;
  } else if (stage === "accepted") {
    activeIndex = 3;
  } else if (stage === "rejected") {
    activeIndex = 2;
    isRejected = true;
  } else if (stage === "returned") {
    activeIndex = 0;
    isReturned = true;
  } else {
    activeIndex = 0;
  }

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
          const isCompleted = idx < activeIndex || (idx === 3 && activeIndex === 3);
          const isCurrent = idx === activeIndex && activeIndex !== 3;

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
                  {isCurrent && <span className="journey-step__pulse" />}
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
          <span>{isReturned ? "⚠️ Returned to student for remediation" : "❌ Rejected by review desk"}</span>
        </div>
      )}
    </div>
  );
}
