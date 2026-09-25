/* The analytics charts, drawn by hand in HTML and SVG.
 *
 * No chart library: the portal ships under a strict Content Security Policy and
 * sits inside UMS, and four small components are less to audit than a library's
 * worth of code. Each follows one set of rules (the colours are validated for
 * colour-blind readers against this portal's own surfaces, light and dark):
 *
 *   - outcomes wear status colours, always beside a word and a sign, never alone;
 *   - bars are thin with a rounded end, touching segments are parted by a 2px gap;
 *   - every chart has a table beside it, so no value is reachable only by hovering;
 *   - hover and keyboard focus show the same readout.
 *
 * Every label is set as text, never as HTML: category names, issuers and reviewer
 * names come from the server and are data.
 */

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { niceTicks, percent, type Segment } from "./chartKit";

export function Legend({ segments, shape = "box" }: { segments: Segment[]; shape?: "box" | "line" }) {
  return (
    <ul className="viz-legend" aria-label="Key">
      {segments.map((segment) => (
        <li key={segment.key} className="viz-legend__item">
          <span
            className={`viz-legend__key viz-legend__key--${shape} viz-tone--${segment.tone}`}
            aria-hidden="true"
          />
          <span className="viz-legend__glyph" aria-hidden="true">
            {segment.glyph}
          </span>
          {segment.label}
        </li>
      ))}
    </ul>
  );
}

/* A chart with a switch to its table: the table is the chart's accessible twin. */
export function Figure({
  title,
  caption,
  table,
  children,
  actions,
}: {
  title: string;
  caption?: string;
  table: ReactNode;
  children: ReactNode;
  actions?: ReactNode;
}) {
  const [asTable, setAsTable] = useState(false);
  const id = useId();
  return (
    <figure className="viz-figure" aria-labelledby={`${id}-title`}>
      <figcaption className="viz-figure__head">
        <span className="viz-figure__title" id={`${id}-title`}>
          {title}
        </span>
        <span className="viz-figure__tools">
          {actions}
          <button
            className="viz-toggle"
            type="button"
            aria-pressed={asTable}
            onClick={() => setAsTable((prior) => !prior)}
          >
            {asTable ? "Show chart" : "Show table"}
          </button>
        </span>
      </figcaption>
      {caption && <p className="viz-figure__caption">{caption}</p>}
      <div className="viz-figure__body">{asTable ? table : children}</div>
    </figure>
  );
}

export interface StackedRow {
  key: string;
  label: string;
  values: Record<string, number>;
  /* Said at the bar's end: the row's total, usually. */
  endLabel?: string;
}

/* Horizontal stacked bars: one row per category, one segment per outcome. */
export function StackedBars({
  rows,
  segments,
  emptyText = "Nothing to show for this selection.",
}: {
  rows: StackedRow[];
  segments: Segment[];
  emptyText?: string;
}) {
  const [tip, setTip] = useState<{ row: string; segment: string; value: number; x: number; y: number } | null>(
    null,
  );
  const max = Math.max(1, ...rows.map((row) => segments.reduce((sum, s) => sum + (row.values[s.key] ?? 0), 0)));
  if (rows.length === 0) return <p className="readout__empty">{emptyText}</p>;
  return (
    <div className="viz-stack" onPointerLeave={() => setTip(null)}>
      <Legend segments={segments} />
      <ul className="viz-stack__rows">
        {rows.map((row) => {
          const total = segments.reduce((sum, s) => sum + (row.values[s.key] ?? 0), 0);
          return (
            <li key={row.key} className="viz-stack__row">
              <span className="viz-stack__label" title={row.label}>
                {row.label}
              </span>
              <span className="viz-stack__track">
                <span className="viz-stack__bar" style={{ width: `${(total / max) * 100}%` }}>
                  {segments.map((segment) => {
                    const value = row.values[segment.key] ?? 0;
                    if (!value) return null;
                    return (
                      <span
                        key={segment.key}
                        className={`viz-stack__segment viz-tone--${segment.tone}`}
                        style={{ flexGrow: value }}
                        tabIndex={0}
                        role="img"
                        aria-label={`${row.label}: ${segment.label} ${value}`}
                        onPointerMove={(event) =>
                          setTip({ row: row.label, segment: segment.label, value, x: event.clientX, y: event.clientY })
                        }
                        onFocus={(event) => {
                          const box = event.currentTarget.getBoundingClientRect();
                          setTip({ row: row.label, segment: segment.label, value, x: box.left + box.width / 2, y: box.top });
                        }}
                        onBlur={() => setTip(null)}
                      />
                    );
                  })}
                </span>
                <span className="viz-stack__end">{row.endLabel ?? total}</span>
              </span>
            </li>
          );
        })}
      </ul>
      {tip && (
        <div className="viz-tip" style={{ left: tip.x, top: tip.y }} role="status">
          <strong>{tip.value}</strong>
          <span>
            {tip.segment} · {tip.row}
          </span>
        </div>
      )}
    </div>
  );
}

/* One bar per row in a single colour: a count against the largest. */
export function Bars({
  rows,
  tone = "series-1",
  format = (value: number) => String(value),
}: {
  rows: { key: string; label: string; value: number; note?: string }[];
  tone?: string;
  format?: (value: number) => string;
}) {
  const max = Math.max(1, ...rows.map((row) => row.value));
  if (rows.length === 0) return <p className="readout__empty">Nothing to show for this selection.</p>;
  return (
    <ul className="viz-stack__rows">
      {rows.map((row) => (
        <li key={row.key} className="viz-stack__row">
          <span className="viz-stack__label" title={row.label}>
            {row.label}
          </span>
          <span className="viz-stack__track">
            <span
              className={`viz-stack__bar viz-stack__bar--single viz-tone--${tone}`}
              style={{ width: `${(row.value / max) * 100}%` }}
              role="img"
              aria-label={`${row.label}: ${format(row.value)}`}
            />
            <span className="viz-stack__end">
              {format(row.value)}
              {row.note && <span className="viz-stack__note"> {row.note}</span>}
            </span>
          </span>
        </li>
      ))}
    </ul>
  );
}

/* The funnel: an ordered ramp from registered to accepted, one hue, darker first. */
export function Funnel({ steps }: { steps: { step: string; students: number }[] }) {
  const first = Math.max(1, steps[0]?.students ?? 1);
  return (
    <ol className="viz-funnel">
      {steps.map((step, index) => (
        <li key={step.step} className="viz-funnel__step">
          <span className="viz-funnel__label">{step.step}</span>
          <span className="viz-stack__track">
            <span
              className={`viz-stack__bar viz-stack__bar--single viz-ord--${index + 1}`}
              style={{ width: `${Math.min(100, (step.students / first) * 100)}%` }}
              role="img"
              aria-label={`${step.step}: ${step.students} students`}
            />
            <span className="viz-stack__end">
              {step.students}
              {index > 0 && steps[0].students > 0 && (
                <span className="viz-stack__note"> · {percent(step.students / steps[0].students)}</span>
              )}
            </span>
          </span>
        </li>
      ))}
    </ol>
  );
}

export interface LineSeries {
  key: string;
  label: string;
  tone: string;
}

/* Lines over time with a crosshair that snaps to the nearest bucket, and one
   readout listing every series there. */
export function LineChart({
  buckets,
  series,
}: {
  buckets: ({ label: string } & Record<string, number | string>)[];
  series: LineSeries[];
}) {
  const box = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(640);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const element = box.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const next = Math.round(entries[0]?.contentRect.width ?? 640);
      if (next > 0) setWidth(next);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const height = 220;
  const pad = { top: 12, right: 16, bottom: 30, left: 36 };
  const plotWidth = Math.max(10, width - pad.left - pad.right);
  const plotHeight = height - pad.top - pad.bottom;
  const peak = Math.max(
    1,
    ...buckets.flatMap((bucket) => series.map((line) => Number(bucket[line.key] ?? 0))),
  );
  const ticks = useMemo(() => niceTicks(peak), [peak]);
  const top = ticks[ticks.length - 1] || 1;
  const x = (index: number) =>
    pad.left + (buckets.length <= 1 ? plotWidth / 2 : (index / (buckets.length - 1)) * plotWidth);
  const y = (value: number) => pad.top + plotHeight - (value / top) * plotHeight;
  /* Every nth label, so they never collide: one per ~70px. */
  const every = Math.max(1, Math.ceil(buckets.length / Math.max(1, Math.floor(plotWidth / 70))));

  if (buckets.length === 0) return <p className="readout__empty">Nothing happened in this period.</p>;

  function pick(clientX: number) {
    const element = box.current;
    if (!element) return;
    const left = element.getBoundingClientRect().left;
    const ratio = (clientX - left - pad.left) / plotWidth;
    const index = Math.round(Math.max(0, Math.min(1, ratio)) * (buckets.length - 1));
    setHover(index);
  }

  const shown = hover === null ? null : buckets[hover];
  return (
    <div className="viz-line" ref={box}>
      <Legend segments={series.map((line) => ({ ...line, glyph: "" }))} shape="line" />
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={`${series.map((line) => line.label).join(", ")} over time`}
        tabIndex={0}
        onPointerMove={(event) => pick(event.clientX)}
        onPointerLeave={() => setHover(null)}
        onKeyDown={(event) => {
          if (event.key === "ArrowRight") setHover((prior) => Math.min(buckets.length - 1, (prior ?? -1) + 1));
          if (event.key === "ArrowLeft") setHover((prior) => Math.max(0, (prior ?? buckets.length) - 1));
        }}
        onBlur={() => setHover(null)}
      >
        {ticks.map((tick) => (
          <g key={tick}>
            <line className="viz-grid" x1={pad.left} x2={width - pad.right} y1={y(tick)} y2={y(tick)} />
            <text className="viz-axis-text" x={pad.left - 6} y={y(tick) + 4} textAnchor="end">
              {tick}
            </text>
          </g>
        ))}
        <line
          className="viz-baseline"
          x1={pad.left}
          x2={width - pad.right}
          y1={y(0)}
          y2={y(0)}
        />
        {buckets.map((bucket, index) =>
          index % every === 0 ? (
            <text
              key={bucket.label}
              className="viz-axis-text"
              x={x(index)}
              y={height - 10}
              textAnchor="middle"
            >
              {String(bucket.label).replace("Week of ", "")}
            </text>
          ) : null,
        )}
        {series.map((line) => (
          <polyline
            key={line.key}
            className={`viz-series viz-stroke--${line.tone}`}
            points={buckets.map((bucket, index) => `${x(index)},${y(Number(bucket[line.key] ?? 0))}`).join(" ")}
          />
        ))}
        {series.map((line) => {
          const last = buckets.length - 1;
          return (
            <circle
              key={`${line.key}-end`}
              className={`viz-dot viz-fill--${line.tone}`}
              cx={x(last)}
              cy={y(Number(buckets[last][line.key] ?? 0))}
              r={4}
            />
          );
        })}
        {hover !== null && (
          <line className="viz-crosshair" x1={x(hover)} x2={x(hover)} y1={pad.top} y2={pad.top + plotHeight} />
        )}
      </svg>
      {shown && (
        <div
          className="viz-tip viz-tip--inline"
          style={{ left: Math.min(Math.max(x(hover!), 90), width - 90) }}
          role="status"
        >
          <span className="viz-tip__title">{shown.label}</span>
          {series.map((line) => (
            <span key={line.key} className="viz-tip__row">
              <span className={`viz-tip__key viz-stroke-key--${line.tone}`} aria-hidden="true" />
              <strong>{Number(shown[line.key] ?? 0)}</strong> {line.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

/* A number and its label: the analytics page's headline figures. */
export function StatTile({
  label,
  value,
  note,
  tone,
}: {
  label: string;
  value: string | number;
  note?: string;
  tone?: "good" | "critical" | "warning" | "serious" | "neutral";
}) {
  return (
    <div className={`viz-tile ${tone ? `viz-tile--${tone}` : ""}`}>
      <span className="viz-tile__label">{label}</span>
      <span className="viz-tile__value">{value}</span>
      {note && <span className="viz-tile__note">{note}</span>}
    </div>
  );
}
