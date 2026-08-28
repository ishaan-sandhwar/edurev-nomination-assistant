/* The criteria ledger.
 *
 * The sweep is the one orchestrated moment in the interface: a hairline descends
 * the ledger and each row resolves as it passes. It is not decoration — it shows
 * what the rule engine actually does, which is check each criterion in order and
 * report the distance to the bar. It replays only when the results change, never
 * on a re-render, so scrolling or expanding a card does not re-trigger it.
 */

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { EligibilityRow, EligibilityStatus, Requirement } from "../api/types";
import { Glyph } from "./Glyph";
import "./Ledger.css";

const STATE_LABEL: Record<EligibilityStatus, string> = {
  eligible: "Eligible",
  not_yet_eligible: "Not yet eligible",
  indeterminate: "More information needed",
  criteria_pending: "Criteria pending",
};

const SWEEP_MS = 520;
const STAGGER_MS = 26;

interface LedgerProps {
  rows: EligibilityRow[];
  claimedCategory: string;
}

export function Ledger({ rows, claimedCategory }: LedgerProps) {
  const ledgerRef = useRef<HTMLDivElement>(null);
  const [evaluating, setEvaluating] = useState(false);

  /* Replay the sweep whenever the evaluation itself changes. Keying on the
     statuses rather than on object identity means a re-render with the same
     answers stays still. */
  const signature = rows.map((row) => `${row.category}:${row.status}`).join("|");

  useLayoutEffect(() => {
    const node = ledgerRef.current;
    if (!node) return;
    node.style.setProperty("--sweep-distance", `${node.offsetHeight}px`);
    setEvaluating(true);
    const timer = window.setTimeout(
      () => setEvaluating(false),
      SWEEP_MS + rows.length * STAGGER_MS,
    );
    return () => window.clearTimeout(timer);
  }, [signature, rows.length]);

  return (
    <div className="ledger" ref={ledgerRef} data-evaluating={evaluating}>
      {rows.map((row) => (
        <CategoryCard
          key={row.category}
          row={row}
          defaultOpen={row.category === claimedCategory || row.is_eligible}
        />
      ))}
    </div>
  );
}

function CategoryCard({ row, defaultOpen }: { row: EligibilityRow; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = `criteria-${row.category}`;

  return (
    <article className="card">
      <button
        type="button"
        className="card__head"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((current) => !current)}
      >
        <span>
          <span className="card__name">{row.label}</span>
          <span className="card__meta">
            {row.requirements.length} criteria
            {row.flags.length > 0 && ` · ${row.flags.length} flagged`}
          </span>
        </span>
        <span className="state" data-state={row.status}>
          {STATE_LABEL[row.status]}
        </span>
      </button>

      {open && (
        <div id={bodyId}>
          <div className="colhead">
            <span>S.No</span>
            <span>Criterion</span>
            <span>Required</span>
            <span>Yours</span>
            <span>Status</span>
          </div>
          <div>
            {row.requirements.map((requirement, index) => (
              <CriterionRow key={requirement.code} requirement={requirement} index={index} />
            ))}
          </div>
        </div>
      )}
    </article>
  );
}

function CriterionRow({ requirement, index }: { requirement: Requirement; index: number }) {
  return (
    <div
      className="row"
      data-status={requirement.status}
      style={{ "--i": index } as React.CSSProperties}
    >
      <span className="row__serial">{index + 1}</span>
      {/* The criterion, and nothing explaining it. The University issues the
          criteria as its own document; restating them here produced a wall of
          text next to the numbers a student actually came to read, and a second
          copy of a rule is a second copy to keep correct. The glyph carries
          status without relying on colour alone. */}
      <span className="row__label">
        <Glyph status={requirement.status} />
        {requirement.description}
      </span>
      <span className="row__num">{requirement.threshold || "—"}</span>
      <span className="row__num">{requirement.observed || "—"}</span>
      <span className="row__gap">{requirement.gap}</span>
    </div>
  );
}

/* Counts animate up rather than snapping, which reads as the page resolving
   rather than repainting. Skipped entirely under reduced motion. */
export function Tally({ rows }: { rows: EligibilityRow[] }) {
  const counts = {
    met: rows.filter((row) => row.status === "eligible").length,
    unknown: rows.filter((row) => row.status === "indeterminate").length,
    unmet: rows.filter((row) => row.status === "not_yet_eligible").length,
  } as const;

  return (
    <div className="tally">
      <TallyItem status="met" count={counts.met} label="eligible" />
      <TallyItem status="unknown" count={counts.unknown} label="need more input" />
      <TallyItem status="unmet" count={counts.unmet} label="not yet eligible" />
    </div>
  );
}

function TallyItem({
  status,
  count,
  label,
}: {
  status: "met" | "unknown" | "unmet";
  count: number;
  label: string;
}) {
  const shown = useCountUp(count);
  return (
    <div className="tally__item">
      <Glyph status={status} />
      <span className="tally__count">{shown}</span>
      <span className="tally__label">{label}</span>
    </div>
  );
}

function useCountUp(target: number, durationMs = 340): number {
  /* Read once, not inside the effect. Someone who has asked for less motion is
     handed `target` straight back below, so the animation state is never
     written at all - which is what keeps this effect from setting state on its
     own first run. */
  const reduced = usePrefersReducedMotion();
  const [value, setValue] = useState(target);

  useEffect(() => {
    if (reduced) return;
    let frame = 0;
    const started = performance.now();
    const step = (now: number) => {
      const progress = Math.min((now - started) / durationMs, 1);
      setValue(Math.round(target * (1 - (1 - progress) ** 3)));
      if (progress < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [target, durationMs, reduced]);

  return reduced ? target : value;
}

/** Whether this viewer has asked the system for reduced motion. */
function usePrefersReducedMotion(): boolean {
  const query = "(prefers-reduced-motion: reduce)";
  const [reduced, setReduced] = useState(() => window.matchMedia(query).matches);

  useEffect(() => {
    const media = window.matchMedia(query);
    const onChange = () => setReduced(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  return reduced;
}
