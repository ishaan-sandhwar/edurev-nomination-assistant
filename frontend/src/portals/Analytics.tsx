/* The analytics page: a Head of Department's own department, or every department
 * for the Head of School and the Coordinator of School.
 *
 * The server decides the reach from the session and sends only what this desk may
 * count (src/analytics/scope.py). Nothing here widens it: a Head of Department's
 * page has no student list, no named outcomes and no department filter, because
 * the server never sends them - not because this component hides them.
 *
 * One filter row scopes everything below it, so every figure on the page agrees
 * with every other. A refresh keeps the last picture on screen, dimmed, rather
 * than flashing empty.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  downloadReport,
  fetchAnalytics,
  fetchAnalyticsStudents,
  fetchStudentRecord,
  saveFile,
  writeAnalyticsSummary,
} from "../api/client";
import type {
  AnalyticsFilters,
  AnalyticsOverview,
  Outcome,
  StudentRecord,
  StudentRow,
  Summary,
} from "../api/types";
import {
  Bars,
  ColumnChart,
  Donut,
  Figure,
  Funnel,
  LineChart,
  ScatterPlot,
  ShareBar,
  StackedBars,
  StatTile,
  WordCloud,
} from "../components/Charts";
import { OUTCOME_SEGMENTS, SIGN, days, percent, type Segment } from "../components/chartKit";
import { Overlay } from "../components/Overlay";
import { Assistant } from "./Assistant";
import { whenDay } from "./Shared";
import { useBackStep } from "../backSteps";
import "./Analytics.css";

const START: AnalyticsFilters = { period: "all", categories: [], departments: [], outcomes: [] };

type Section = "overview" | "reasons" | "accepted" | "people" | "reports" | "ask";

const SECTIONS: { key: Section; label: string }[] = [
  { key: "overview", label: "Overview" },
  { key: "reasons", label: "Why not accepted" },
  { key: "accepted", label: "What gets accepted" },
  { key: "people", label: "People" },
  { key: "reports", label: "Reports" },
  { key: "ask", label: "Ask the assistant" },
];

const AGE_TONES = ["good", "warning", "serious", "critical"];

/* The moves a reviewer makes, in the order the outcome bars read: good to bad. */
const DECISION_SEGMENTS: Segment[] = [
  { key: "accepted", label: "Accepted", glyph: SIGN.accepted, tone: "good" },
  { key: "held", label: "Put on hold", glyph: SIGN.hold, tone: "warning" },
  { key: "returned", label: "Returned", glyph: SIGN.returned, tone: "serious" },
  { key: "rejected", label: "Rejected", glyph: SIGN.rejected, tone: "critical" },
];

const REVIEWER_SEGMENTS: Segment[] = [
  { key: "passed", label: "Passed on or accepted", glyph: SIGN.accepted, tone: "good" },
  { key: "held", label: "Put on hold", glyph: SIGN.hold, tone: "warning" },
  { key: "returned", label: "Returned", glyph: SIGN.returned, tone: "serious" },
  { key: "rejected", label: "Rejected", glyph: SIGN.rejected, tone: "critical" },
];

const UNIT_WORD: Record<string, string> = { day: "day", week: "week", month: "month" };

export function AnalyticsPortal({ embedded = false }: { embedded?: boolean }) {
  const [filters, setFilters] = useState<AnalyticsFilters>(START);
  const [data, setData] = useState<AnalyticsOverview | null>(null);
  /* Which filters the data on screen was counted for. Loading is derived from it:
     while the two differ, a fresh count is on its way and the old one is dimmed. */
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [section, setSection] = useState<Section>("overview");
  // The browser's Back from any other section returns to the overview.
  useBackStep(section !== "overview", () => setSection("overview"));
  const [summary, setSummary] = useState<Summary | null>(null);
  const [writing, setWriting] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);

  const wanted = JSON.stringify(filters);
  const loading = loadedFor !== wanted;

  useEffect(() => {
    const controller = new AbortController();
    fetchAnalytics(filters, controller.signal)
      .then((body) => {
        setData(body);
        setSummary(body.summary);
        setError(null);
        setLoadedFor(JSON.stringify(filters));
      })
      .catch((cause) => {
        if (cause instanceof DOMException && cause.name === "AbortError") return;
        setError(cause instanceof ApiError ? cause.message : "Could not load the analytics.");
        setLoadedFor(JSON.stringify(filters));
      });
    return () => controller.abort();
  }, [filters]);

  const write = useCallback(async () => {
    setWriting(true);
    try {
      setSummary(await writeAnalyticsSummary(filters));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "The summary could not be written.");
    } finally {
      setWriting(false);
    }
  }, [filters]);

  if (!data) {
    return (
      <section className="panel">
        {error ? <p className="notice notice--gap">{error}</p> : <p className="fineprint">Counting…</p>}
      </section>
    );
  }

  const school = data.viewer.reach === "school";
  const applied = appliedFilters(data, filters);
  return (
    <div className={`analytics ${embedded ? "analytics--embedded" : ""}`}>
      <header className="analytics__head">
        <div>
          <h2 className="analytics__title">{data.viewer.scope_label}</h2>
          <p className="analytics__meta">
            <span>
              {data.viewer.name}, {data.viewer.designation}
            </span>
            <span>Counted {whenDay(data.generated_at)}</span>
            {data.headline.samples > 0 && (
              <span>Includes {data.headline.samples} sample nominations for demonstration</span>
            )}
          </p>
        </div>
      </header>

      {/* The sections and the filters on one row. The filters scope every section
          and every download, so the button stays in reach on each of them - but
          they are chosen now and then, and a whole row of them above the page
          pushed every chart down on a laptop screen. */}
      <div className="analytics__bar">
        <nav className="tabs analytics__tabs" aria-label="Analytics sections">
          {SECTIONS.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`tab ${section === item.key ? "tab--on" : ""}`}
              onClick={() => setSection(item.key)}
            >
              {item.label}
            </button>
          ))}
        </nav>
        <button
          className={`analytics__filter-button ${applied.length > 0 ? "analytics__filter-button--on" : ""}`}
          type="button"
          onClick={() => setFiltersOpen(true)}
          aria-haspopup="dialog"
        >
          <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
            <path d="M3 5h14M6 10h8M9 15h2" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          </svg>
          Filters
          {applied.length > 0 && <span className="analytics__filter-count">{applied.length}</span>}
        </button>
      </div>

      {applied.length > 0 && (
        <div className="analytics__applied" aria-label="Filters applied">
          {applied.map((chip) => (
            <span key={chip.key} className="analytics__chip">
              {chip.label}
              <button
                type="button"
                className="analytics__chip-remove"
                aria-label={`Remove the filter ${chip.label}`}
                onClick={() => setFilters(chip.without)}
              >
                ×
              </button>
            </span>
          ))}
          <button className="linkish analytics__clear" type="button" onClick={() => setFilters(START)}>
            Clear all
          </button>
        </div>
      )}
      {error && <p className="notice notice--gap">{error}</p>}

      <Overlay
        open={filtersOpen}
        onClose={() => setFiltersOpen(false)}
        title="Filters"
        subtitle="They apply to every section and to every download."
        kind="drawer"
        size="sm"
        footer={
          <>
            {applied.length > 0 && (
              <button className="button button--quiet" type="button" onClick={() => setFilters(START)}>
                Clear filters
              </button>
            )}
            <button className="button button--primary" type="button" onClick={() => setFiltersOpen(false)}>
              Done
            </button>
          </>
        }
      >
        <FilterFields data={data} filters={filters} onChange={setFilters} />
      </Overlay>

      <div className={`analytics__body ${loading ? "analytics__body--loading" : ""}`} aria-busy={loading}>
        {section === "overview" && (
          <Overview data={data} onNarrow={(part) => setFilters({ ...filters, ...part })} />
        )}
        {section === "reasons" && (
          <Reasons data={data} summary={summary} writing={writing} onWrite={write} />
        )}
        {section === "accepted" && <Accepted data={data} />}
        {section === "people" && <People data={data} filters={filters} school={school} />}
        {section === "reports" && <Reports data={data} filters={filters} />}
        {section === "ask" && <Assistant reach={data.viewer.reach} on={data.assistant_on} />}
      </div>
    </div>
  );
}

/* What is narrowing the counts, as chips a person can read and remove one by one. */
function appliedFilters(
  data: AnalyticsOverview,
  filters: AnalyticsFilters,
): { key: string; label: string; without: AnalyticsFilters }[] {
  const options = data.options;
  const chips: { key: string; label: string; without: AnalyticsFilters }[] = [];
  if (filters.period !== "all") {
    const named = options.periods.find((period) => period.key === filters.period)?.label ?? filters.period;
    const label =
      filters.period === "custom"
        ? `${filters.from || "the start"} to ${filters.to || "today"}`
        : named;
    chips.push({ key: "period", label, without: { ...filters, period: "all", from: undefined, to: undefined } });
  }
  for (const category of filters.categories) {
    chips.push({
      key: `category-${category}`,
      label: options.categories.find((option) => option.value === category)?.label ?? category,
      without: { ...filters, categories: filters.categories.filter((value) => value !== category) },
    });
  }
  for (const department of filters.departments) {
    chips.push({
      key: `department-${department}`,
      label: department,
      without: { ...filters, departments: filters.departments.filter((value) => value !== department) },
    });
  }
  for (const outcome of filters.outcomes) {
    chips.push({
      key: `outcome-${outcome}`,
      label: options.outcomes.find((option) => option.value === outcome)?.label ?? outcome,
      without: { ...filters, outcomes: filters.outcomes.filter((value) => value !== outcome) },
    });
  }
  return chips;
}

function FilterFields({
  data,
  filters,
  onChange,
}: {
  data: AnalyticsOverview;
  filters: AnalyticsFilters;
  onChange: (next: AnalyticsFilters) => void;
}) {
  const options = data.options;
  return (
    <div className="analytics__filter-fields" role="group" aria-label="Filters">
      <label className="field analytics__filter">
        <span className="field__label">Period</span>
        <select
          className="field__input"
          value={filters.period}
          onChange={(event) => onChange({ ...filters, period: event.target.value })}
        >
          {options.periods.map((period) => (
            <option key={period.key} value={period.key}>
              {period.label}
            </option>
          ))}
        </select>
      </label>
      {filters.period === "custom" && (
        <>
          <label className="field analytics__filter">
            <span className="field__label">From</span>
            <input
              className="field__input"
              type="date"
              value={filters.from ?? ""}
              onChange={(event) => onChange({ ...filters, from: event.target.value })}
            />
          </label>
          <label className="field analytics__filter">
            <span className="field__label">To</span>
            <input
              className="field__input"
              type="date"
              value={filters.to ?? ""}
              onChange={(event) => onChange({ ...filters, to: event.target.value })}
            />
          </label>
        </>
      )}
      <label className="field analytics__filter">
        <span className="field__label">Category</span>
        <select
          className="field__input"
          value={filters.categories[0] ?? ""}
          onChange={(event) =>
            onChange({ ...filters, categories: event.target.value ? [event.target.value] : [] })
          }
        >
          <option value="">All categories</option>
          {options.categories.map((category) => (
            <option key={category.value} value={category.value}>
              {category.label}
            </option>
          ))}
        </select>
      </label>
      {options.departments.length > 0 && (
        <label className="field analytics__filter">
          <span className="field__label">Department</span>
          <select
            className="field__input"
            value={filters.departments[0] ?? ""}
            onChange={(event) =>
              onChange({ ...filters, departments: event.target.value ? [event.target.value] : [] })
            }
          >
            <option value="">All departments</option>
            {options.departments.map((department) => (
              <option key={department} value={department}>
                {department}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className="field analytics__filter">
        <span className="field__label">Outcome</span>
        <select
          className="field__input"
          value={filters.outcomes[0] ?? ""}
          onChange={(event) =>
            onChange({
              ...filters,
              outcomes: event.target.value ? [event.target.value as Outcome] : [],
            })
          }
        >
          <option value="">Every outcome</option>
          {options.outcomes.map((outcome) => (
            <option key={outcome.value} value={outcome.value}>
              {outcome.label}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}

function Overview({
  data,
  onNarrow,
}: {
  data: AnalyticsOverview;
  /* Narrow every section to what was clicked: a category, an outcome. */
  onNarrow: (part: Partial<AnalyticsFilters>) => void;
}) {
  const [oldestOpen, setOldestOpen] = useState(false);
  const top = data.headline;
  const school = data.viewer.reach === "school";
  const attention = data.attention;
  const needs =
    attention.over_a_week + attention.holds_past_deadline + attention.waiting_for_a_head + attention.full_desks.length;
  const outcome = (key: string) => () => onNarrow({ outcomes: [key as Outcome] });
  const category = (key: string) => onNarrow({ categories: [key] });

  const categoryRows = data.by_category.map((row) => ({
    key: row.category,
    label: row.label,
    values: row as unknown as Record<string, number>,
    endLabel: `${row.submitted}`,
  }));
  const buckets = data.timeline.buckets.map((bucket) => ({
    ...bucket,
    decided: bucket.accepted + bucket.rejected,
  }));
  /* Running totals: a day with nothing submitted is a flat step, not a fall to
     zero, so a quiet fortnight reads as quiet rather than as a saw blade. */
  let submittedSoFar = 0;
  let decidedSoFar = 0;
  const running = buckets.map((bucket) => {
    submittedSoFar += Number(bucket.submitted ?? 0);
    decidedSoFar += Number(bucket.decided ?? 0);
    return { ...bucket, submitted: submittedSoFar, decided: decidedSoFar };
  });

  return (
    <>
      <div className="viz-tiles">
        <StatTile
          label={school ? "Registered on EDU Revolution" : "Registered in your department"}
          value={top.registered}
          note={school ? undefined : `${top.school_registered} across the school`}
        />
        <StatTile label="Students who applied" value={top.applied} note={`${top.submitted} nominations`} />
        <StatTile
          label={`${SIGN.accepted} Accepted`}
          value={top.accepted}
          tone="good"
          meter={top.acceptance_rate}
          note={`${percent(top.acceptance_rate)} of decided`}
          onPick={top.accepted ? outcome("accepted") : undefined}
        />
        <StatTile label={`${SIGN.rejected} Rejected`} value={top.rejected} tone="critical" onPick={top.rejected ? outcome("rejected") : undefined} />
        <StatTile
          label={`${SIGN.review} In review`}
          value={top.in_review}
          tone="neutral"
          note={`${top.waiting_over_a_week} over a week`}
          onPick={top.in_review ? outcome("in_review") : undefined}
        />
        <StatTile
          label={`${SIGN.hold} On hold`}
          value={top.on_hold}
          tone="warning"
          note={`${attention.holds_past_deadline} past deadline`}
          onPick={top.on_hold ? outcome("on_hold") : undefined}
        />
        <StatTile label={`${SIGN.returned} Returned for changes`} value={top.returned} tone="serious" onPick={top.returned ? outcome("returned") : undefined} />
        <StatTile label="Days to a decision" value={top.median_days_to_decision ?? "—"} note="median" />
      </div>


      {needs > 0 && (
        <section className="panel analytics__attention" aria-labelledby="attention-title">
          <header className="panel__head">
            <h3 className="panel__title" id="attention-title">
              Needs attention
            </h3>
            {attention.oldest.length > 0 && (
              <button className="viz-toggle" type="button" onClick={() => setOldestOpen(true)}>
                Waiting longest
              </button>
            )}
          </header>
          <ul className="attention-tiles">
            {attention.over_a_week > 0 && (
              <li className="attention-tile attention-tile--warning">
                <strong>{attention.over_a_week}</strong>
                <span>waited over a week on a desk</span>
              </li>
            )}
            {attention.holds_past_deadline > 0 && (
              <li className="attention-tile attention-tile--serious">
                <strong>{attention.holds_past_deadline}</strong>
                <span>on hold past the deadline - extend, return or reject</span>
              </li>
            )}
            {attention.waiting_for_a_head > 0 && (
              <li className="attention-tile attention-tile--warning">
                <strong>{attention.waiting_for_a_head}</strong>
                <span>waiting for a Head of Department with room</span>
              </li>
            )}
            {attention.full_desks.map((desk) => (
              <li key={desk.name} className="attention-tile attention-tile--neutral">
                <strong>
                  {desk.open_now}/{desk.capacity}
                </strong>
                <span>{desk.name}&rsquo;s desk is full</span>
              </li>
            ))}
          </ul>
          {attention.oldest.length > 0 && (
            <Overlay open={oldestOpen} onClose={() => setOldestOpen(false)} title="Waiting longest" size="lg">
            <div className="viz-table-wrap">
              <table className="viz-table">
                <thead>
                  <tr>
                    {school && <th scope="col">Student</th>}
                    {school && <th scope="col">Claim</th>}
                    <th scope="col">Category</th>
                    <th scope="col">Where it is</th>
                    {school && <th scope="col">Desk</th>}
                    <th scope="col" className="viz-num">
                      Days
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {attention.oldest.slice(0, 6).map((row, index) => (
                    <tr key={index}>
                      {school && <td>{row.student}</td>}
                      {school && <td>{row.title}</td>}
                      <td>{row.category}</td>
                      <td>{row.where_now}</td>
                      {school && <td>{row.desk}</td>}
                      <td className="viz-num">{row.days_waiting.toFixed(1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            </Overlay>
          )}
        </section>
      )}

      <div className="analytics__grid">
        {/* A whole in five parts, at a glance: a ring rather than another bar
            (6 October 2026). The key carries every count and share. */}
        <Figure
          title="Where every nomination stands"
          caption="Every submitted nomination in this selection, by where it stands now."
          hint="Click a part to see only those."
          table={
            <SimpleTable
              head={["Where it stands", "Nominations", "Share"]}
              rows={OUTCOME_SEGMENTS.map((segment) => {
                const value = top[segment.key as keyof typeof top] as number;
                return [segment.label, String(value), percent(top.submitted ? value / top.submitted : null)];
              })}
            />
          }
        >
          <Donut
            label="Submitted nominations, by where they stand"
            centre="submitted"
            segments={OUTCOME_SEGMENTS}
            values={{
              accepted: top.accepted,
              in_review: top.in_review,
              on_hold: top.on_hold,
              returned: top.returned,
              rejected: top.rejected,
            }}
            onPick={(key) => outcome(key)()}
          />
          {top.submitted === 0 && (
            <p className="readout__empty">Nothing has been submitted in this selection.</p>
          )}
        </Figure>
        <Figure
          title="Outcomes by category"
          caption="Every submitted nomination, by where it stands now."
          hint="Click a category to see only that one."
          table={<CategoryTable data={data} />}
        >
          <StackedBars rows={categoryRows} segments={OUTCOME_SEGMENTS} onPick={category} />
        </Figure>
        <Figure
          title="Submitted and decided so far"
          caption={`Running totals, by ${data.timeline.unit}. Decided counts accepted and rejected; the table has every move in each ${data.timeline.unit}.`}
          table={<TimelineTable data={data} />}
        >
          <LineChart
            buckets={running}
            series={[
              { key: "submitted", label: "Submitted", tone: "series-1" },
              { key: "decided", label: "Decided", tone: "series-2" },
            ]}
          />
        </Figure>
      </div>

      <div className="analytics__grid">
        <Figure
          title={`Decisions each ${UNIT_WORD[data.timeline.unit] ?? "period"}`}
          caption="What reviewers did, by when they did it: accepted, put on hold, returned or rejected."
          table={<TimelineTable data={data} />}
        >
          <ColumnChart buckets={buckets} segments={DECISION_SEGMENTS} />
        </Figure>
        {/* Two measures of each category, one dot each (6 October 2026): a rate on
            two decisions and a rate on fifty no longer look alike. */}
        <Figure
          title="Acceptance and how many were decided"
          caption="Each dot is a category: how many of its nominations were decided (across), and how many of those were accepted (up)."
          hint="Click a dot to see only that category."
          table={<CategoryTable data={data} />}
        >
          <ScatterPlot
            xLabel="Decided"
            yLabel="Accepted"
            onPick={category}
            points={data.by_category
              .filter((row) => row.acceptance_rate !== null && row.accepted + row.rejected > 0)
              .map((row) => ({
                key: row.category,
                label: row.label,
                x: row.accepted + row.rejected,
                y: row.acceptance_rate ?? 0,
              }))}
            emptyText="Nothing has been decided in this selection."
          />
        </Figure>
      </div>

      <div className="analytics__grid">
        <Figure
          title="How far students get"
          caption="Students, not nominations: registered, started one, submitted one, had one decided, had one accepted."
          table={
            <SimpleTable
              head={["Step", "Students"]}
              rows={data.funnel.map((step) => [step.step, String(step.students)])}
            />
          }
        >
          <Funnel steps={data.funnel} />
        </Figure>
        <Figure
          title="Time to decide"
          caption="From reaching a desk to the move made there."
          table={
            <SimpleTable
              head={["Desk", "Moves", "Typical (median)", "Most within"]}
              rows={data.turnaround.map((row) => [row.stage, String(row.decisions), days(row.median_days), days(row.p90_days)])}
            />
          }
        >
          <Bars
            rows={data.turnaround.map((row) => ({
              key: row.stage,
              label: row.stage,
              value: row.median_days ?? 0,
              note: row.p90_days !== null ? `· most within ${days(row.p90_days)}` : undefined,
            }))}
            format={(value) => days(value)}
          />
          <p className="viz-subhead">In review now, by how long it has waited</p>
          <ul className="viz-stack__rows">
            {data.aging.bands.map((band, index) => (
              <li key={band.band} className="viz-stack__row">
                <span className="viz-stack__label">{band.band}</span>
                <span className="viz-stack__track">
                  <span
                    className={`viz-stack__bar viz-stack__bar--single viz-tone--${AGE_TONES[index]}`}
                    style={{ width: `${(band.count / Math.max(1, ...data.aging.bands.map((b) => b.count))) * 100}%` }}
                    role="img"
                    aria-label={`${band.band}: ${band.count}`}
                  />
                  <span className="viz-stack__end">{band.count}</span>
                </span>
              </li>
            ))}
          </ul>
        </Figure>
      </div>

      <div className="analytics__grid">
        <Figure
          title="Waiting now, by desk"
          caption="Nominations in review today, by the desk they are waiting at."
          table={
            <SimpleTable
              head={["Waiting at", "Nominations"]}
              rows={data.aging.where.map((row) => [row.where, String(row.count)])}
            />
          }
        >
          <Bars
            rows={data.aging.where.map((row) => ({ key: row.where, label: row.where, value: row.count }))}
            emptyText="Nothing is waiting for a decision."
          />
        </Figure>
        <Figure
          title="Days to a decision, by category"
          caption="The typical number of days (the median), from submission to the final decision."
          hint="Click a category to see only that one."
          table={<CategoryTable data={data} />}
        >
          <Bars
            onPick={category}
            rows={data.by_category
              .filter((row) => row.median_days !== null)
              .map((row) => ({ key: row.category, label: row.label, value: row.median_days ?? 0 }))}
            format={(value) => days(value)}
            emptyText="Nothing has been decided in this selection."
          />
        </Figure>
      </div>

      <div className="viz-tiles viz-tiles--small">
        <StatTile
          label="Documents confirmed on the issuer's own page"
          value={percent(data.checks.confirmed_share)}
          note={`${data.checks.confirmed_by_issuer} of ${data.checks.documents}`}
        />
        <StatTile
          label="Documents also used in another nomination"
          value={data.checks.documents_used_before}
          note="a fact about the document, never the student"
        />
        <StatTile label="Drafts not yet submitted" value={top.drafts} note="counted, never listed" />
        <StatTile
          label="Sent back, then accepted"
          value={data.reasons.resubmitted_then_accepted}
          note="returns and holds that worked"
        />
      </div>
    </>
  );
}

function CategoryTable({ data }: { data: AnalyticsOverview }) {
  return (
    <SimpleTable
      head={["Category", "Submitted", "Accepted", "Rejected", "Returned", "On hold", "In review", "Acceptance", "Median days"]}
      rows={data.by_category.map((row) => [
        row.label,
        String(row.submitted),
        String(row.accepted),
        String(row.rejected),
        String(row.returned),
        String(row.on_hold),
        String(row.in_review),
        percent(row.acceptance_rate),
        days(row.median_days),
      ])}
    />
  );
}

function TimelineTable({ data }: { data: AnalyticsOverview }) {
  return (
    <SimpleTable
      head={["Period", "Submitted", "Accepted", "Rejected", "Returned", "Put on hold", "Sent again"]}
      rows={data.timeline.buckets.map((bucket) => [
        bucket.label,
        String(bucket.submitted),
        String(bucket.accepted),
        String(bucket.rejected),
        String(bucket.returned),
        String(bucket.held),
        String(bucket.resubmitted),
      ])}
    />
  );
}

/* A figure the page prints: a count, a percentage, days, or a dash for none. An ID
   such as a registration number is text, whatever its digits. */
const FIGURE = /^(—|-?[\d,.]+( ?(%|d))?|\d+ of \d+)$/;

function numericColumns(head: string[], rows: string[][]): boolean[] {
  return head.map(
    (title, index) =>
      index > 0 &&
      !/registration/i.test(title) &&
      rows.every((row) => row[index] === undefined || row[index] === "" || FIGURE.test(row[index])),
  );
}

function SimpleTable({ head, rows, caption }: { head: string[]; rows: string[][]; caption?: string }) {
  if (rows.length === 0) return <p className="readout__empty">Nothing to show for this selection.</p>;
  const numeric = numericColumns(head, rows);
  return (
    <div className="viz-table-wrap">
      <table className="viz-table">
        {caption && <caption>{caption}</caption>}
        <thead>
          <tr>
            {head.map((cell, index) => (
              <th key={cell} scope="col" className={numeric[index] ? "viz-num" : undefined}>
                {cell}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex} className={numeric[cellIndex] ? "viz-num" : undefined}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Reasons({
  data,
  summary,
  writing,
  onWrite,
}: {
  data: AnalyticsOverview;
  summary: Summary | null;
  writing: boolean;
  onWrite: () => void;
}) {
  const reasons = data.reasons;
  const total = reasons.rejected + reasons.returned + reasons.on_hold;
  return (
    <>
      <section className="panel" aria-labelledby="summary-title">
        <header className="panel__head">
          <h3 className="panel__title" id="summary-title">
            In short
          </h3>
          <button className="button" type="button" onClick={onWrite} disabled={writing || total === 0}>
            {writing ? "Writing…" : summary?.method === "assistant" ? "Write again" : "Write a summary"}
          </button>
        </header>
        {summary ? (
          <div className="analytics__summary">
            <p className="lede">{summary.text}</p>
            {summary.points.length > 0 && (
              <>
                <p className="viz-subhead">Most common problems</p>
                <ul>
                  {summary.points.map((point) => (
                    <li key={point}>{point}</li>
                  ))}
                </ul>
              </>
            )}
            {summary.advice.length > 0 && (
              <>
                <p className="viz-subhead">What to tell students before they apply</p>
                <ul>
                  {summary.advice.map((point) => (
                    <li key={point}>{point}</li>
                  ))}
                </ul>
              </>
            )}
            <p className="fineprint">
              {summary.method === "assistant"
                ? `Written by the assistant on this server from ${summary.based_on} reasons, with students' names taken out first. Check it against the reasons below.`
                : "From the counts below."}
              {summary.dropped > 0 && ` ${summary.dropped} sentences were left out by the checks.`}
              {summary.note && ` ${summary.note}`}
            </p>
          </div>
        ) : (
          <p className="fineprint">
            {total === 0
              ? "Nothing here was rejected, returned or put on hold."
              : `${reasons.rejected} rejected, ${reasons.returned} returned for changes, ${reasons.on_hold} on hold. Write a summary to read them in a few lines.`}
          </p>
        )}
      </section>

      <Figure
        title="Kinds of reason"
        caption="Each reason is sorted by the words in it, so one reason can count under more than one kind. Names are taken out of the examples."
        table={
          <SimpleTable
            head={["Kind of reason", "Times", "In rejections", "In returns and holds"]}
            rows={reasons.themes.map((theme) => [theme.label, String(theme.count), String(theme.rejected), String(theme.returned)])}
          />
        }
      >
        <StackedBars
          rows={reasons.themes.map((theme) => ({
            key: theme.label,
            label: theme.label,
            values: { rejected: theme.rejected, returned: theme.returned },
          }))}
          segments={[
            { key: "rejected", label: "In rejections", glyph: "✕", tone: "critical" },
            { key: "returned", label: "In returns and holds", glyph: "↩", tone: "serious" },
          ]}
          emptyText="No reasons in this selection."
        />
      </Figure>

      {/* The words themselves, larger for more often (6 October 2026): what the
          kinds above are made of, read at a glance. */}
      <Figure
        title="Words reviewers used most"
        caption="Each word is counted once per reason and shown when two or more reasons used it. Students' names are taken out first."
        table={
          <SimpleTable
            head={["Word", "Reasons using it"]}
            rows={(reasons.words ?? []).map((item) => [item.word, String(item.count)])}
          />
        }
      >
        <WordCloud
          words={reasons.words ?? []}
          emptyText="No word has come up in two reasons yet."
        />
      </Figure>

      <div className="analytics__grid">
        {reasons.themes.slice(0, 4).map((theme) => (
          <section key={theme.label} className="panel">
            <header className="panel__head">
              <h3 className="panel__title">{theme.label}</h3>
              <span className="chip chip--pending">{theme.count}</span>
            </header>
            <ul className="analytics__quotes">
              {theme.examples.map((example) => (
                <li key={example}>“{example}”</li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      <div className="analytics__grid">
        <Figure
          title="Reasons by category"
          caption="Reasons given for rejections, returns and holds, by the category of the nomination."
          table={
            <SimpleTable
              head={["Category", "Reasons", "Most common", "Then"]}
              rows={reasons.by_category.map((row) => [
                row.label,
                String(row.count),
                row.themes[0]?.label ?? "",
                row.themes[1]?.label ?? "",
              ])}
            />
          }
        >
          <Bars
            rows={reasons.by_category.map((row) => ({
              key: row.label,
              label: row.label,
              value: row.count,
              note: row.themes[0] ? `· mostly ${row.themes[0].label.toLowerCase()}` : undefined,
            }))}
            emptyText="No reasons in this selection."
          />
        </Figure>
        <Figure
          title="Where rejections are made"
          caption="The desk each rejection was made at."
          table={
            <SimpleTable
              head={["Desk", "Rejections"]}
              rows={reasons.rejected_at.map((row) => [row.desk, String(row.count)])}
            />
          }
        >
          <Bars
            rows={reasons.rejected_at.map((row) => ({ key: row.desk, label: row.desk, value: row.count }))}
            emptyText="Nothing was rejected in this selection."
          />
        </Figure>
      </div>
    </>
  );
}

function Accepted({ data }: { data: AnalyticsOverview }) {
  const categories = data.accepted_most.categories;
  const [chosen, setChosen] = useState<string>(categories[0]?.category ?? "");
  const shown = categories.find((category) => category.category === chosen) ?? categories[0];
  return (
    <>
      <Figure
        title="Accepted most often"
        caption="The issuer printed on the documents - a platform, a company, an NGO, a journal, a patent office - across every category."
        table={
          <SimpleTable
            head={["Issuer", "Nominations", "Accepted", "Rejected", "Acceptance"]}
            rows={data.accepted_most.overall_issuers.map((row) => [
              row.name,
              String(row.submitted),
              String(row.accepted),
              String(row.rejected),
              percent(row.acceptance_rate),
            ])}
          />
        }
      >
        <Bars
          tone="good"
          rows={data.accepted_most.overall_issuers.map((row) => ({
            key: row.name,
            label: row.name,
            value: row.accepted,
            note: `of ${row.submitted}`,
          }))}
        />
      </Figure>

      {categories.length > 0 && shown && (
        <section className="analytics__section" aria-labelledby="accepted-category">
          <header className="analytics__section-head">
            <h3 className="panel__title" id="accepted-category">
              In one category
            </h3>
            <select
              className="field__input analytics__inline-select"
              value={shown.category}
              aria-label="Category"
              onChange={(event) => setChosen(event.target.value)}
            >
              {categories.map((category) => (
                <option key={category.category} value={category.category}>
                  {category.label} ({category.accepted} accepted)
                </option>
              ))}
            </select>
          </header>
          <div className="analytics__grid">
            <Figure
              title="Issuers"
              caption={`Accepted, out of the nominations in ${shown.label}.`}
              table={
                <SimpleTable
                  head={["Issuer", "Nominations", "Accepted", "Acceptance"]}
                  rows={shown.issuers.map((row) => [row.name, String(row.submitted), String(row.accepted), percent(row.acceptance_rate)])}
                />
              }
            >
              <Bars
                tone="good"
                rows={shown.issuers.map((row) => ({
                  key: row.name,
                  label: row.name,
                  value: row.accepted,
                  note: `of ${row.submitted}`,
                }))}
              />
            </Figure>
            <Figure
              title="Kinds of document"
              caption={`Accepted, out of the nominations in ${shown.label}.`}
              table={
                <SimpleTable
                  head={["Kind", "Nominations", "Accepted", "Acceptance"]}
                  rows={shown.kinds.map((row) => [row.name, String(row.submitted), String(row.accepted), percent(row.acceptance_rate)])}
                />
              }
            >
              <Bars
                tone="good"
                rows={shown.kinds.map((row) => ({
                  key: row.name,
                  label: row.name,
                  value: row.accepted,
                  note: `of ${row.submitted}`,
                }))}
              />
            </Figure>
          </div>
        </section>
      )}

      {data.courses.length > 0 && (
        <Figure
          title="Courses claims were matched to"
          caption="The Standing Committee decides the course a benefit is granted in; this is where the claims pointed."
          table={
            <SimpleTable
              head={["Course", "Nominations", "Accepted"]}
              rows={data.courses.map((row) => [row.course, String(row.submitted), String(row.accepted)])}
            />
          }
        >
          <StackedBars
            rows={data.courses.map((row) => ({
              key: row.course,
              label: row.course,
              values: { accepted: row.accepted, other: Math.max(0, row.submitted - row.accepted) },
              endLabel: `${row.submitted}`,
            }))}
            segments={[
              { key: "accepted", label: "Accepted", glyph: "✓", tone: "good" },
              { key: "other", label: "Not accepted, or not yet", glyph: "◷", tone: "neutral" },
            ]}
          />
        </Figure>
      )}
    </>
  );
}

function People({ data, filters, school }: { data: AnalyticsOverview; filters: AnalyticsFilters; school: boolean }) {
  /* Every reviewer is listed so nobody is missing from it, but those with nothing on
     their desk and no move in the period fold away until asked for. */
  const [everyone, setEveryone] = useState(false);
  const working = data.staff.filter((row) => row.decided > 0 || row.open_now > 0 || row.held > 0);
  const idle = data.staff.length - working.length;
  const staffRows = everyone ? data.staff : working;
  return (
    <>
      <section className="panel" aria-labelledby="applicants-title">
        <header className="panel__head">
          <h3 className="panel__title" id="applicants-title">
            Who applied most
          </h3>
        </header>
        {!school && (
          <p className="fineprint">
            Counts only. Outcomes are not shown beside names on your desk, because you review these
            students' next nominations.
          </p>
        )}
        <SimpleTable
          head={
            school
              ? ["Student", "Registration", "Department", "Submitted", "Accepted", "Rejected", "In review"]
              : ["Student", "Registration", "Programme", "Submitted", "Categories"]
          }
          rows={data.applicants.map((row) =>
            school
              ? [
                  row.name,
                  row.registration_number,
                  row.department ?? "",
                  String(row.submitted),
                  String(row.accepted ?? 0),
                  String(row.rejected ?? 0),
                  String(row.in_review ?? 0),
                ]
              : [row.name, row.registration_number, row.programme, String(row.submitted), String(row.categories)],
          )}
        />
      </section>

      {school ? (
        <>
          <Figure
            title="Departments"
            caption="Registered students, and what their nominations came to."
            table={
              <SimpleTable
                head={["Department", "Registered", "Applied", "Submitted", "Accepted", "Rejected", "Acceptance", "Median days"]}
                rows={data.by_department.map((row) => [
                  row.department,
                  String(row.registered),
                  String(row.applied),
                  String(row.submitted),
                  String(row.accepted),
                  String(row.rejected),
                  percent(row.acceptance_rate),
                  days(row.median_days),
                ])}
              />
            }
          >
            <StackedBars
              rows={data.by_department.map((row) => ({
                key: row.department,
                label: row.department,
                values: row as unknown as Record<string, number>,
                endLabel: `${row.submitted} · ${row.registered} registered`,
              }))}
              segments={OUTCOME_SEGMENTS}
            />
          </Figure>

          <div className="analytics__grid">
            <Figure
              title="Reviewers' moves in this period"
              caption="What each reviewer decided, by kind of move."
              table={<StaffTable rows={working} />}
            >
              <StackedBars
                rows={working
                  .filter((row) => row.decided > 0 || row.held > 0)
                  .map((row) => ({
                    key: `${row.name}-${row.desk}`,
                    label: row.name,
                    values: {
                      passed: row.passed_on + row.accepted,
                      held: row.held,
                      returned: row.returned,
                      rejected: row.rejected,
                    },
                  }))}
                segments={REVIEWER_SEGMENTS}
                emptyText="No reviewer has made a move in this period."
              />
            </Figure>
            <Figure
              title="On their desks now"
              caption="Nominations waiting with each reviewer today, against the most a Head of Department holds."
              table={<StaffTable rows={working} />}
            >
              <Bars
                rows={[...working]
                  .filter((row) => row.open_now > 0)
                  .sort((first, second) => second.open_now - first.open_now)
                  .map((row) => ({
                    key: `${row.name}-${row.desk}`,
                    label: row.name,
                    value: row.open_now,
                    note: row.capacity ? `of ${row.capacity}` : undefined,
                  }))}
                emptyText="Nothing is waiting on any desk."
              />
            </Figure>
          </div>

          <section className="panel" aria-labelledby="staff-title">
            <header className="panel__head">
              <h3 className="panel__title" id="staff-title">
                Reviewers
              </h3>
            </header>
            <p className="fineprint">
              Every Head of Department, Committee member and Category Incharge: what is on their desk
              now and the moves they made in this period.
            </p>
            <StaffTable rows={staffRows} />
            {idle > 0 && (
              <button className="button button--quiet" type="button" onClick={() => setEveryone((prior) => !prior)}>
                {everyone ? "Hide reviewers with nothing yet" : `Show ${idle} reviewers with nothing yet`}
              </button>
            )}
          </section>

          <StudentsDirectory filters={filters} />
        </>
      ) : (
        <section className="panel" aria-labelledby="desk-title">
          <header className="panel__head">
            <h3 className="panel__title" id="desk-title">
              Your desk
            </h3>
          </header>
          <div className="viz-tiles viz-tiles--small">
            <StatTile label="On your desk now" value={data.own_desk.open_now ?? 0} />
            <StatTile label="Oldest waiting" value={days(data.own_desk.oldest_open_days)} />
            <StatTile label={`${SIGN.accepted} Passed on`} value={data.own_desk.passed_on ?? 0} tone="good" />
            <StatTile label={`${SIGN.returned} Returned`} value={data.own_desk.returned ?? 0} tone="serious" />
            <StatTile label={`${SIGN.rejected} Rejected`} value={data.own_desk.rejected ?? 0} tone="critical" />
            <StatTile label="Your median" value={days(data.own_desk.median_days)} note="to decide" />
          </div>
          <ShareBar
            label="Your moves in this period"
            segments={[
              { key: "passed", label: "Passed on", glyph: "✓", tone: "good" },
              { key: "returned", label: "Returned", glyph: "↩", tone: "serious" },
              { key: "rejected", label: "Rejected", glyph: "✕", tone: "critical" },
            ]}
            values={{
              passed: data.own_desk.passed_on ?? 0,
              returned: data.own_desk.returned ?? 0,
              rejected: data.own_desk.rejected ?? 0,
            }}
          />
          <p className="fineprint">
            Everything on your desk, including claims routed to you from other departments.
          </p>
        </section>
      )}
    </>
  );
}

function StaffTable({ rows }: { rows: AnalyticsOverview["staff"] }) {
  return (
    <SimpleTable
      head={["Name", "Desk", "Department or category", "On desk", "Oldest (days)", "Decisions", "Put on hold", "Median days"]}
      rows={rows.map((row) => [
        row.name,
        row.desk,
        row.department,
        row.capacity ? `${row.open_now} of ${row.capacity}` : String(row.open_now),
        row.oldest_open_days === null ? "—" : row.oldest_open_days.toFixed(1),
        String(row.decided),
        String(row.held),
        days(row.median_days),
      ])}
    />
  );
}

function StudentsDirectory({ filters }: { filters: AnalyticsFilters }) {
  const [search, setSearch] = useState("");
  const [rows, setRows] = useState<StudentRow[]>([]);
  const [total, setTotal] = useState(0);
  const [open, setOpen] = useState<StudentRecord | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      fetchAnalyticsStudents(filters, search, controller.signal)
        .then((body) => {
          setRows(body.students);
          setTotal(body.total);
          setError(null);
        })
        .catch((cause) => {
          if (cause instanceof DOMException && cause.name === "AbortError") return;
          setError(cause instanceof ApiError ? cause.message : "Could not load the students.");
        });
    }, 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [filters, search]);

  const shown = useMemo(() => rows.slice(0, 50), [rows]);

  async function openStudent(registration: string): Promise<void> {
    try {
      setOpen(await fetchStudentRecord(registration));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not open that student.");
    }
  }

  return (
    <section className="panel" aria-labelledby="students-title">
      <header className="panel__head">
        <h3 className="panel__title" id="students-title">
          Students
        </h3>
        <span className="chip chip--pending">{total}</span>
      </header>
      <label className="field">
        <span className="field__label">Find a student</span>
        <input
          className="field__input"
          type="search"
          value={search}
          maxLength={80}
          placeholder="Name, registration number or programme"
          onChange={(event) => setSearch(event.target.value)}
        />
      </label>
      {error && <p className="notice notice--gap">{error}</p>}
      <div className="viz-table-wrap">
        <table className="viz-table">
          <thead>
            <tr>
              <th scope="col">Student</th>
              <th scope="col">Registration</th>
              <th scope="col">Department</th>
              <th scope="col" className="viz-num">Submitted</th>
              <th scope="col" className="viz-num">Accepted</th>
              <th scope="col" className="viz-num">Rejected</th>
              <th scope="col" className="viz-num">Open</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => (
              <tr key={row.registration_number || row.name}>
                <td>
                  <button className="linkish" type="button" onClick={() => openStudent(row.registration_number)}>
                    {row.name}
                  </button>
                </td>
                <td>{row.registration_number}</td>
                <td>{row.department}</td>
                <td className="viz-num">{row.submitted}</td>
                <td className="viz-num">{row.accepted}</td>
                <td className="viz-num">{row.rejected}</td>
                <td className="viz-num">{row.in_review + row.on_hold}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > shown.length && (
        <p className="fineprint">Showing 50 of {rows.length}. Narrow the search, or download the Students report.</p>
      )}

      {open && (
        <div className="analytics__student" role="region" aria-label={`${open.name}'s nominations`}>
          <header className="panel__head">
            <h4 className="panel__title">
              {open.name} · {open.registration_number}
            </h4>
            <button className="button button--quiet" type="button" onClick={() => setOpen(null)}>
              Close
            </button>
          </header>
          <p className="fineprint">
            {open.programme || "Programme not stated"} · {open.department}
            {open.allocated_hod && ` · Head of Department: ${open.allocated_hod}`}
          </p>
          <ol className="analytics__student-list">
            {open.nominations.map((item, index) => (
              <li key={index}>
                <strong>{item.title}</strong> - {item.category}
                <span className="analytics__student-outcome"> · {item.outcome}</span>
                <span className="fineprint"> · {item.where_now}</span>
                {item.reason && <p className="fineprint">Reason: {item.reason}</p>}
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}

function Reports({ data, filters }: { data: AnalyticsOverview; filters: AnalyticsFilters }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  async function take(kind: string, format: "xlsx" | "csv", style: "designed" | "plain") {
    const key = `${kind}-${format}-${style}`;
    setBusy(key);
    setMessage(null);
    try {
      const file = await downloadReport(kind, format, style, filters);
      saveFile(file);
      setMessage(`${file.filename} downloaded - ${file.rows} rows.`);
    } catch (cause) {
      setMessage(cause instanceof ApiError ? cause.message : "That report could not be built.");
    } finally {
      setBusy(null);
    }
  }

  const master = data.reports.find((report) => report.key === "master");
  const others = data.reports.filter((report) => report.key !== "master");
  return (
    <>
      {master && (
        <section className="panel analytics__master" aria-labelledby="master-title">
          <header className="panel__head">
            <h3 className="panel__title" id="master-title">
              Master report
            </h3>
          </header>
          <p className="lede">
            Every sheet in one workbook - key figures, nominations, {data.viewer.reach === "school" ? "students, departments, reviewers, " : ""}
            categories, timeline, reasons and what gets accepted - with the filters above applied.
          </p>
          <div className="actions">
            <button className="button button--primary" type="button" disabled={busy !== null} onClick={() => take("master", "xlsx", "designed")}>
              {busy === "master-xlsx-designed" ? "Building…" : "Designed Excel"}
            </button>
            <button className="button" type="button" disabled={busy !== null} onClick={() => take("master", "xlsx", "plain")}>
              Plain Excel
            </button>
            <button className="button" type="button" disabled={busy !== null} onClick={() => take("master", "csv", "plain")}>
              CSV files (zip)
            </button>
          </div>
        </section>
      )}
      {message && <p className="notice notice--met">{message}</p>}
      <ul className="analytics__reports">
        {others.map((report) => (
          <li key={report.key} className="analytics__report">
            <div>
              <strong>{report.title}</strong>
              <p className="fineprint">{report.description}</p>
            </div>
            <div className="analytics__report-actions">
              <button className="button" type="button" disabled={busy !== null} onClick={() => take(report.key, "xlsx", "designed")}>
                {busy === `${report.key}-xlsx-designed` ? "Building…" : "Excel"}
              </button>
              <button className="button button--quiet" type="button" disabled={busy !== null} onClick={() => take(report.key, "csv", "plain")}>
                CSV
              </button>
            </div>
          </li>
        ))}
      </ul>
      <p className="fineprint">
        Every download is recorded with who took it. Files are built on request and not kept on the
        server. {data.viewer.reach === "department" && "Your reports carry no student names beside outcomes."}
      </p>
    </>
  );
}
