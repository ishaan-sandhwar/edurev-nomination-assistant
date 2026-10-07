/* The analytics charts, drawn by hand in HTML and SVG.
 *
 * No chart library: the portal ships under a strict Content Security Policy and
 * sits inside UMS, and a few small components are less to audit than a library's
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

import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { InfoButton } from "./InfoButton";
import { Overlay } from "./Overlay";
import { niceTicks, percent, type Segment } from "./chartKit";

/* Enter or Space on a focused mark does what a click does. */
function activate(event: KeyboardEvent, act: () => void): void {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    act();
  }
}

/* The readout that follows the pointer over a bar: value first, then what it is. */
interface Tip {
  value: string;
  label: string;
  x: number;
  y: number;
}

function TipBox({ tip }: { tip: Tip | null }) {
  if (!tip) return null;
  return (
    <div className="viz-tip" style={{ left: tip.x, top: tip.y }} role="status">
      <strong>{tip.value}</strong>
      <span>{tip.label}</span>
    </div>
  );
}

/* Where a focused mark's tooltip sits: above its middle. */
function above(element: Element): { x: number; y: number } {
  const box = element.getBoundingClientRect();
  return { x: box.left + box.width / 2, y: box.top };
}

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

/* A chart with its table one click away: the table is the chart's accessible
   twin. It opens in a box over the page rather than replacing the chart, so a
   card keeps its size and the grid of cards stays even. */
export function Figure({
  title,
  caption,
  hint,
  table,
  children,
  actions,
}: {
  title: string;
  /* What the chart counts. Behind the "i", not printed under the title: worth
     having, not worth reading every time. */
  caption?: string;
  /* One short line under the title for what a reader can do here ("Click a bar to
     see only that category"). */
  hint?: string;
  table: ReactNode;
  children: ReactNode;
  actions?: ReactNode;
}) {
  const [tableOpen, setTableOpen] = useState(false);
  const id = useId();
  return (
    <figure className="viz-figure" aria-labelledby={`${id}-title`}>
      <figcaption className="viz-figure__head">
        <span className="viz-figure__title" id={`${id}-title`}>
          {title}
          {caption && <InfoButton title={title} text={caption} label="What this chart counts" />}
        </span>
        <span className="viz-figure__tools">
          {actions}
          <button
            className="viz-toggle"
            type="button"
            aria-haspopup="dialog"
            onClick={() => setTableOpen(true)}
          >
            Table
          </button>
        </span>
      </figcaption>
      {hint && <p className="viz-figure__hint">{hint}</p>}
      <div className="viz-figure__body">{children}</div>
      <Overlay
        open={tableOpen}
        onClose={() => setTableOpen(false)}
        title={title}
        subtitle={caption}
        size="lg"
      >
        {table}
      </Overlay>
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
  onPick,
}: {
  rows: StackedRow[];
  segments: Segment[];
  emptyText?: string;
  /* A row that can be chosen - a category to narrow the page to. */
  onPick?: (key: string) => void;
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
            <li
              key={row.key}
              className={`viz-stack__row ${onPick ? "viz-stack__row--pick" : ""}`}
              onClick={onPick ? () => onPick(row.key) : undefined}
              onKeyDown={onPick ? (event) => activate(event, () => onPick(row.key)) : undefined}
              tabIndex={onPick ? 0 : undefined}
              role={onPick ? "button" : undefined}
              aria-label={onPick ? `Show only ${row.label}` : undefined}
            >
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

/* One bar per row in a single colour: a count against the largest, or a share
   against a fixed whole (``scale`` 100 for percentages), so 50% never fills the
   track just because it is the largest. */
export function Bars({
  rows,
  tone = "series-1",
  format = (value: number) => String(value),
  scale,
  emptyText = "Nothing to show for this selection.",
  onPick,
}: {
  /* ``tone`` on a row overrides the chart's, for a row that is a state (a
     severity); the row's note must then say the state in words. */
  rows: { key: string; label: string; value: number; note?: string; tone?: string }[];
  tone?: string;
  format?: (value: number) => string;
  scale?: number;
  emptyText?: string;
  onPick?: (key: string) => void;
}) {
  const [tip, setTip] = useState<Tip | null>(null);
  const max = scale ?? Math.max(1, ...rows.map((row) => row.value));
  if (rows.length === 0) return <p className="readout__empty">{emptyText}</p>;
  return (
    <div className="viz-stack" onPointerLeave={() => setTip(null)}>
      <ul className="viz-stack__rows">
        {rows.map((row) => {
          const said = { value: format(row.value), label: row.note ? `${row.label} ${row.note}` : row.label };
          return (
            <li
              key={row.key}
              className={`viz-stack__row ${onPick ? "viz-stack__row--pick" : ""}`}
              onClick={onPick ? () => onPick(row.key) : undefined}
              onKeyDown={onPick ? (event) => activate(event, () => onPick(row.key)) : undefined}
              onPointerMove={(event) => setTip({ ...said, x: event.clientX, y: event.clientY })}
              onFocus={(event) => setTip({ ...said, ...above(event.currentTarget) })}
              onBlur={() => setTip(null)}
              tabIndex={0}
              role={onPick ? "button" : undefined}
              aria-label={`${row.label}: ${format(row.value)}${onPick ? ". Show only this" : ""}`}
            >
              <span className="viz-stack__label" title={row.label}>
                {row.label}
              </span>
              <span className="viz-stack__track">
                <span
                  className={`viz-stack__bar viz-stack__bar--single viz-tone--${row.tone ?? tone}`}
                  style={{ width: `${Math.min(100, (row.value / max) * 100)}%` }}
                />
                <span className="viz-stack__end">
                  {format(row.value)}
                  {row.note && <span className="viz-stack__note"> {row.note}</span>}
                </span>
              </span>
            </li>
          );
        })}
      </ul>
      <TipBox tip={tip} />
    </div>
  );
}

/* The funnel: an ordered ramp from registered to accepted, one hue, darker first. */
export function Funnel({ steps }: { steps: { step: string; students: number }[] }) {
  const [tip, setTip] = useState<Tip | null>(null);
  const first = Math.max(1, steps[0]?.students ?? 1);
  return (
    <div className="viz-stack" onPointerLeave={() => setTip(null)}>
    <ol className="viz-funnel">
      {steps.map((step, index) => (
        <li
          key={step.step}
          className="viz-funnel__step"
          tabIndex={0}
          onPointerMove={(event) =>
            setTip({
              value: `${step.students} students`,
              label: index > 0 && steps[0].students > 0 ? `${step.step} · ${percent(step.students / steps[0].students)} of all` : step.step,
              x: event.clientX,
              y: event.clientY,
            })
          }
          onFocus={(event) =>
            setTip({ value: `${step.students} students`, label: step.step, ...above(event.currentTarget) })
          }
          onBlur={() => setTip(null)}
        >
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
    <TipBox tip={tip} />
    </div>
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
              /* The last date ends at the plot's edge rather than centring past it. */
              textAnchor={index === buckets.length - 1 && buckets.length > 1 ? "end" : "middle"}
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

/* A rounded top on a column that stands on the baseline: the data end is round,
   the base is square. */
function roundedTop(left: number, top: number, width: number, height: number, radius: number): string {
  const r = Math.max(0, Math.min(radius, height, width / 2));
  const bottom = top + height;
  const right = left + width;
  return [
    `M${left},${bottom}`,
    `L${left},${top + r}`,
    `Q${left},${top} ${left + r},${top}`,
    `L${right - r},${top}`,
    `Q${right},${top} ${right},${top + r}`,
    `L${right},${bottom}`,
    "Z",
  ].join(" ");
}

/* Columns over time, stacked by outcome: what was decided in each period. The
   segments stand in the legend's order from the baseline up, parted by a 2px gap;
   the readout lists every segment of the column under the pointer or the keyboard
   focus, so no value is reachable by colour alone. */
export function ColumnChart({
  buckets,
  segments,
  emptyText = "Nothing was decided in this period.",
}: {
  buckets: ({ label: string } & Record<string, number | string>)[];
  segments: Segment[];
  emptyText?: string;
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

  const totals = buckets.map((bucket) =>
    segments.reduce((sum, segment) => sum + Number(bucket[segment.key] ?? 0), 0),
  );
  const peak = Math.max(1, ...totals);
  const ticks = useMemo(() => niceTicks(peak), [peak]);

  if (buckets.length === 0 || totals.every((total) => total === 0)) {
    return <p className="readout__empty">{emptyText}</p>;
  }

  const height = 220;
  const pad = { top: 12, right: 12, bottom: 30, left: 36 };
  const plotWidth = Math.max(10, width - pad.left - pad.right);
  const plotHeight = height - pad.top - pad.bottom;
  const top = ticks[ticks.length - 1] || 1;
  const band = plotWidth / buckets.length;
  const columnWidth = Math.max(4, Math.min(28, band * 0.62));
  const middle = (index: number) => pad.left + band * index + band / 2;
  const y = (value: number) => pad.top + plotHeight - (value / top) * plotHeight;
  const every = Math.max(1, Math.ceil(buckets.length / Math.max(1, Math.floor(plotWidth / 70))));

  function pick(clientX: number) {
    const element = box.current;
    if (!element) return;
    const left = element.getBoundingClientRect().left;
    const index = Math.floor((clientX - left - pad.left) / band);
    setHover(Math.max(0, Math.min(buckets.length - 1, index)));
  }

  const shown = hover === null ? null : buckets[hover];
  return (
    <div className="viz-line" ref={box}>
      <Legend segments={segments} />
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={`${segments.map((segment) => segment.label).join(", ")} in each period`}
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
        {buckets.map((bucket, index) => {
          const left = middle(index) - columnWidth / 2;
          const parts = segments
            .map((segment) => ({ segment, value: Number(bucket[segment.key] ?? 0) }))
            .filter((part) => part.value > 0);
          let base = 0;
          return (
            <g
              key={`${bucket.label}-${index}`}
              className={hover !== null && hover !== index ? "viz-col viz-col--dim" : "viz-col"}
            >
              {parts.map((part, partIndex) => {
                const lower = y(base);
                const upper = y(base + part.value);
                base += part.value;
                const gap = partIndex > 0 ? 2 : 0;
                const tall = Math.max(1, lower - upper - gap);
                const tone = `viz-fill--${part.segment.tone}`;
                return partIndex === parts.length - 1 ? (
                  <path key={part.segment.key} className={tone} d={roundedTop(left, upper, columnWidth, tall, 4)} />
                ) : (
                  <rect key={part.segment.key} className={tone} x={left} y={upper} width={columnWidth} height={tall} />
                );
              })}
            </g>
          );
        })}
        <line className="viz-baseline" x1={pad.left} x2={width - pad.right} y1={y(0)} y2={y(0)} />
        {buckets.map((bucket, index) =>
          index % every === 0 ? (
            <text
              key={`label-${bucket.label}-${index}`}
              className="viz-axis-text"
              x={middle(index)}
              y={height - 10}
              textAnchor="middle"
            >
              {String(bucket.label).replace("Week of ", "")}
            </text>
          ) : null,
        )}
      </svg>
      {shown && hover !== null && (
        <div
          className="viz-tip viz-tip--inline"
          style={{ left: Math.min(Math.max(middle(hover), 90), width - 90) }}
          role="status"
        >
          <span className="viz-tip__title">
            {shown.label} · {totals[hover]}
          </span>
          {segments.map((segment) => (
            <span key={segment.key} className="viz-tip__row">
              <span className={`viz-tip__box viz-tone--${segment.tone}`} aria-hidden="true" />
              <span aria-hidden="true">{segment.glyph}</span>
              <strong>{Number(shown[segment.key] ?? 0)}</strong> {segment.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

/* A whole split into its parts, in one bar: where every nomination stands now. The
   key under it carries each part's count and share, so the bar needs no labels of
   its own, and a part too thin to see is still read there. */
export function ShareBar({
  segments,
  values,
  label,
  showEmpty = true,
  compact = false,
  hero = false,
  onPick,
}: {
  segments: Segment[];
  values: Record<string, number>;
  label: string;
  /* A page of totals lists every part, nought included; a short list of one
     person's nominations lists only the parts it has. */
  showEmpty?: boolean;
  compact?: boolean;
  /* The page's lead figure: a taller bar, its total said beside it. */
  hero?: boolean;
  /* A part that can be chosen - an outcome to narrow the page to. */
  onPick?: (key: string) => void;
}) {
  const [tip, setTip] = useState<{ segment: string; value: number; x: number; y: number } | null>(null);
  const total = segments.reduce((sum, segment) => sum + (values[segment.key] ?? 0), 0);
  if (total === 0) return null;
  return (
    <div
      className={`viz-share ${compact ? "viz-share--compact" : ""} ${hero ? "viz-share--hero" : ""}`}
      onPointerLeave={() => setTip(null)}
    >
      {hero && (
        <p className="viz-share__total">
          <strong>{total}</strong> {label}
        </p>
      )}
      <span
        className="viz-share__bar"
        role="img"
        aria-label={`${label}: ${segments.map((segment) => `${segment.label} ${values[segment.key] ?? 0}`).join(", ")}`}
      >
        {segments.map((segment) => {
          const value = values[segment.key] ?? 0;
          if (!value) return null;
          return (
            <span
              key={segment.key}
              className={`viz-share__part viz-tone--${segment.tone} ${onPick ? "viz-share__part--pick" : ""}`}
              style={{ flexGrow: value }}
              onClick={onPick ? () => onPick(segment.key) : undefined}
              onPointerMove={(event) =>
                setTip({ segment: segment.label, value, x: event.clientX, y: event.clientY })
              }
            />
          );
        })}
      </span>
      <ul className="viz-legend viz-legend--share" aria-label="Key">
        {segments
          .filter((segment) => showEmpty || (values[segment.key] ?? 0) > 0)
          .map((segment) => {
          const value = values[segment.key] ?? 0;
          const body = (
            <>
              <span className={`viz-legend__key viz-legend__key--box viz-tone--${segment.tone}`} aria-hidden="true" />
              <span className="viz-legend__glyph" aria-hidden="true">
                {segment.glyph}
              </span>
              {segment.label}
              <strong className="viz-share__count">{value}</strong>
              <span className="viz-share__pct">{percent(value / total)}</span>
            </>
          );
          return (
            <li key={segment.key} className="viz-legend__item">
              {onPick && value > 0 ? (
                <button
                  type="button"
                  className="viz-legend__pick"
                  onClick={() => onPick(segment.key)}
                  aria-label={`Show only ${segment.label}: ${value}`}
                >
                  {body}
                </button>
              ) : (
                body
              )}
            </li>
          );
        })}
      </ul>
      {tip && (
        <div className="viz-tip" style={{ left: tip.x, top: tip.y }} role="status">
          <strong>{tip.value}</strong>
          <span>
            {tip.segment} · {percent(tip.value / total)}
          </span>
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
  meter,
  onPick,
}: {
  label: string;
  value: string | number;
  note?: string;
  tone?: "good" | "critical" | "warning" | "serious" | "neutral";
  /* A share, 0 to 1, drawn as a thin meter under the number. */
  meter?: number | null;
  /* The tile narrows the page to what it counts. */
  onPick?: () => void;
}) {
  const body = (
    <>
      <span className="viz-tile__label">{label}</span>
      <span className="viz-tile__value">{value}</span>
      {meter !== undefined && meter !== null && (
        <span className="viz-tile__meter" aria-hidden="true">
          <i
            className={`viz-tone--${tone ?? "series-1"}`}
            style={{ width: `${Math.max(0, Math.min(1, meter)) * 100}%` }}
          />
        </span>
      )}
      {note && <span className="viz-tile__note">{note}</span>}
    </>
  );
  return onPick ? (
    <button
      type="button"
      className={`viz-tile viz-tile--pick ${tone ? `viz-tile--${tone}` : ""}`}
      onClick={onPick}
      aria-label={`${label}: ${value}. Show only these`}
    >
      {body}
    </button>
  ) : (
    <div className={`viz-tile ${tone ? `viz-tile--${tone}` : ""}`}>{body}</div>
  );
}

/* The path of one part of a ring, from one angle to another (radians, clockwise
   from three o'clock). A whole ring is drawn as two halves, so it closes. */
function ringPath(centre: number, outer: number, inner: number, from: number, to: number): string {
  if (to - from >= Math.PI * 2 - 1e-6) {
    return `${ringPath(centre, outer, inner, from, from + Math.PI)} ${ringPath(
      centre,
      outer,
      inner,
      from + Math.PI,
      from + Math.PI * 2,
    )}`;
  }
  const point = (radius: number, angle: number) =>
    `${(centre + radius * Math.cos(angle)).toFixed(2)} ${(centre + radius * Math.sin(angle)).toFixed(2)}`;
  const large = to - from > Math.PI ? 1 : 0;
  return (
    `M ${point(outer, from)} A ${outer} ${outer} 0 ${large} 1 ${point(outer, to)} ` +
    `L ${point(inner, to)} A ${inner} ${inner} 0 ${large} 0 ${point(inner, from)} Z`
  );
}

/* A whole and its parts as a ring, the total in the middle (6 October 2026: not
   every share has to be a bar). For part-to-whole at a glance and a handful of
   parts only - the key beside it carries each part's count and share, so a part
   too thin to see is still read there, and a close comparison belongs in a bar. */
export function Donut({
  segments,
  values,
  label,
  centre,
  showEmpty = true,
  onPick,
}: {
  segments: Segment[];
  values: Record<string, number>;
  /* What the whole is, for a screen reader. */
  label: string;
  /* One or two words under the total in the middle. */
  centre: string;
  showEmpty?: boolean;
  onPick?: (key: string) => void;
}) {
  const [tip, setTip] = useState<{ segment: string; value: number; x: number; y: number } | null>(null);
  const total = segments.reduce((sum, segment) => sum + (values[segment.key] ?? 0), 0);
  if (total === 0) return null;

  const size = 168;
  const middle = size / 2;
  const outer = 78;
  const inner = 56;
  const parts = segments.filter((segment) => (values[segment.key] ?? 0) > 0);
  // 2px of surface between neighbouring parts, measured on the outer edge.
  const gap = parts.length > 1 ? 2 / outer : 0;
  const arcs = parts.map((segment, index) => {
    const before = parts.slice(0, index).reduce((sum, item) => sum + (values[item.key] ?? 0), 0);
    const value = values[segment.key] ?? 0;
    const start = -Math.PI / 2 + (before / total) * Math.PI * 2;
    const sweep = (value / total) * Math.PI * 2;
    return { segment, value, from: start + gap / 2, to: start + sweep - gap / 2 };
  });

  return (
    <div className="viz-donut" onPointerLeave={() => setTip(null)}>
      <svg
        className="viz-donut__ring"
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        role="img"
        aria-label={`${label}: ${segments.map((segment) => `${segment.label} ${values[segment.key] ?? 0}`).join(", ")}`}
      >
        {arcs.map(({ segment, value, from, to }) => (
          <path
            key={segment.key}
            className={`viz-fill--${segment.tone} ${onPick ? "viz-donut__part--pick" : ""}`}
            d={ringPath(middle, outer, inner, from, to)}
            tabIndex={onPick ? 0 : undefined}
            role={onPick ? "button" : undefined}
            aria-label={onPick ? `Show only ${segment.label}: ${value}` : undefined}
            onClick={onPick ? () => onPick(segment.key) : undefined}
            onKeyDown={onPick ? (event) => activate(event, () => onPick(segment.key)) : undefined}
            onPointerMove={(event) =>
              setTip({ segment: segment.label, value, x: event.clientX, y: event.clientY })
            }
            onFocus={(event) => setTip({ segment: segment.label, value, ...above(event.currentTarget) })}
            onBlur={() => setTip(null)}
          />
        ))}
        <text className="viz-donut__total" x={middle} y={middle + 4} textAnchor="middle">
          {total}
        </text>
        <text className="viz-donut__centre" x={middle} y={middle + 22} textAnchor="middle">
          {centre}
        </text>
      </svg>
      <ul className="viz-legend viz-legend--share viz-donut__key" aria-label="Key">
        {segments
          .filter((segment) => showEmpty || (values[segment.key] ?? 0) > 0)
          .map((segment) => {
            const value = values[segment.key] ?? 0;
            const body = (
              <>
                <span
                  className={`viz-legend__key viz-legend__key--box viz-tone--${segment.tone}`}
                  aria-hidden="true"
                />
                <span className="viz-legend__glyph" aria-hidden="true">
                  {segment.glyph}
                </span>
                {segment.label}
                <strong className="viz-share__count">{value}</strong>
                <span className="viz-share__pct">{percent(value / total)}</span>
              </>
            );
            return (
              <li key={segment.key} className="viz-legend__item">
                {onPick && value > 0 ? (
                  <button
                    type="button"
                    className="viz-legend__pick"
                    onClick={() => onPick(segment.key)}
                    aria-label={`Show only ${segment.label}: ${value}`}
                  >
                    {body}
                  </button>
                ) : (
                  body
                )}
              </li>
            );
          })}
      </ul>
      {tip && (
        <div className="viz-tip" style={{ left: tip.x, top: tip.y }} role="status">
          <strong>{tip.value}</strong>
          <span>
            {tip.segment} · {percent(tip.value / total)}
          </span>
        </div>
      )}
    </div>
  );
}

export interface ScatterPoint {
  key: string;
  label: string;
  x: number;
  /* A share, 0 to 1. */
  y: number;
}

/* Two measures of the same things, one dot each: how many were decided and how
   many of those were accepted, by category. A rate on two decisions and a rate on
   fifty look the same in a bar; here they sit far apart. One series, one colour;
   the busiest, the highest and the lowest are named on the chart, and every dot
   says itself on hover or focus. */
export function ScatterPlot({
  points,
  xLabel,
  yLabel,
  onPick,
  emptyText,
}: {
  points: ScatterPoint[];
  xLabel: string;
  yLabel: string;
  onPick?: (key: string) => void;
  emptyText: string;
}) {
  const box = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(560);
  const [hover, setHover] = useState<string | null>(null);

  useEffect(() => {
    const element = box.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const next = Math.round(entries[0]?.contentRect.width ?? 560);
      if (next > 0) setWidth(next);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const peak = Math.max(1, ...points.map((point) => point.x));
  const xTicks = useMemo(() => niceTicks(peak), [peak]);

  if (points.length === 0) return <p className="readout__empty">{emptyText}</p>;

  const height = 240;
  const pad = { top: 22, right: 20, bottom: 40, left: 44 };
  const plotWidth = Math.max(10, width - pad.left - pad.right);
  const plotHeight = height - pad.top - pad.bottom;
  const xTop = xTicks[xTicks.length - 1] || 1;
  const sx = (value: number) => pad.left + (value / xTop) * plotWidth;
  const sy = (value: number) => pad.top + plotHeight - value * plotHeight;
  const yTicks = [0, 0.25, 0.5, 0.75, 1];

  /* Named on the chart, not every dot: the busiest, the highest and the lowest. */
  const named = new Set<string>();
  const byX = [...points].sort((a, b) => b.x - a.x);
  const byY = [...points].sort((a, b) => b.y - a.y);
  [byX[0], byY[0], byY[byY.length - 1]].forEach((point) => {
    if (point) named.add(point.key);
  });

  const shown = points.find((point) => point.key === hover) ?? null;
  return (
    <div className="viz-scatter" ref={box}>
      <svg width={width} height={height} role="img" aria-label={`${yLabel} against ${xLabel}`}>
        <text className="viz-axis-text viz-scatter__title" x={pad.left} y={12}>
          {yLabel}
        </text>
        {yTicks.map((tick) => (
          <g key={tick}>
            <line className="viz-grid" x1={pad.left} x2={width - pad.right} y1={sy(tick)} y2={sy(tick)} />
            <text className="viz-axis-text" x={pad.left - 6} y={sy(tick) + 4} textAnchor="end">
              {percent(tick)}
            </text>
          </g>
        ))}
        <line className="viz-baseline" x1={pad.left} x2={width - pad.right} y1={sy(0)} y2={sy(0)} />
        {xTicks.map((tick) => (
          <text
            key={tick}
            className="viz-axis-text"
            x={sx(tick)}
            y={pad.top + plotHeight + 16}
            textAnchor="middle"
          >
            {tick}
          </text>
        ))}
        <text
          className="viz-axis-text viz-scatter__title"
          x={pad.left + plotWidth}
          y={height - 4}
          textAnchor="end"
        >
          {xLabel}
        </text>
        {points.map((point) => {
          const cx = sx(point.x);
          const cy = sy(point.y);
          const leftward = cx > pad.left + plotWidth - 120;
          return (
            <g key={point.key}>
              <circle
                className="viz-dot viz-fill--series-1"
                cx={cx}
                cy={cy}
                r={hover === point.key ? 7 : 5}
              />
              {named.has(point.key) && (
                <text
                  className="viz-scatter__label"
                  x={leftward ? cx - 10 : cx + 10}
                  y={cy + 4}
                  textAnchor={leftward ? "end" : "start"}
                >
                  {point.label}
                </text>
              )}
              {/* A target bigger than the dot, for a finger as much as a pointer. */}
              <circle
                className={`viz-hit ${onPick ? "viz-hit--pick" : ""}`}
                cx={cx}
                cy={cy}
                r={13}
                tabIndex={0}
                role={onPick ? "button" : "img"}
                aria-label={`${point.label}: ${point.x} decided, ${percent(point.y)} accepted`}
                onPointerEnter={() => setHover(point.key)}
                onPointerLeave={() => setHover(null)}
                onFocus={() => setHover(point.key)}
                onBlur={() => setHover(null)}
                onClick={onPick ? () => onPick(point.key) : undefined}
                onKeyDown={onPick ? (event) => activate(event, () => onPick(point.key)) : undefined}
              />
            </g>
          );
        })}
      </svg>
      {shown && (
        <div
          className="viz-tip viz-tip--inline"
          style={{ left: Math.min(Math.max(sx(shown.x), 90), width - 90), top: sy(shown.y) - 8 }}
          role="status"
        >
          <span className="viz-tip__title">{shown.label}</span>
          <span className="viz-tip__row">
            <strong>{percent(shown.y)}</strong> accepted, of {shown.x} decided
          </span>
        </div>
      )}
    </div>
  );
}

/* The words reviewers used most, larger for more often (6 October 2026). A word
   is counted once per reason and shown only when two or more reasons used it, with
   students' names already taken out on the server. Set in ink, not colour - these
   are words to read - with the most used in the middle. Exact counts are in the
   table and on hover. */
export function WordCloud({
  words,
  emptyText,
}: {
  words: { word: string; count: number }[];
  emptyText: string;
}) {
  if (words.length === 0) return <p className="readout__empty">{emptyText}</p>;
  const peak = Math.max(...words.map((item) => item.count));
  const ranked = [...words].sort((a, b) => b.count - a.count || a.word.localeCompare(b.word));
  // The most used in the middle: each next word goes alternately after and before.
  const arranged: typeof ranked = [];
  ranked.forEach((item, index) => {
    if (index % 2 === 0) arranged.push(item);
    else arranged.unshift(item);
  });
  return (
    <ul className="viz-cloud" aria-label="Words reviewers used most; larger means more often">
      {arranged.map((item) => {
        const weight = Math.sqrt(item.count / peak);
        return (
          <li
            key={item.word}
            className={`viz-cloud__word ${weight > 0.7 ? "viz-cloud__word--lead" : ""}`}
            style={{ fontSize: `${(0.78 + weight * 1.3).toFixed(2)}rem` }}
            title={`${item.word}: in ${item.count} reasons`}
          >
            {item.word}
          </li>
        );
      })}
    </ul>
  );
}
