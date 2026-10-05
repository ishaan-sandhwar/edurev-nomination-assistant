/* A Head of Department's routing profile: the domains they cover, the courses they
 * teach, and in their own words what an achievement is worth in those courses.
 *
 * One component for two people. A Head of Department edits their own from the
 * Committee portal; the Internal Team edits anyone's from its panel. Which door is
 * open is the `api` passed in (client.ts: ownProfileApi, adminProfileApi) - the
 * screen is the same either way, and the server checks who may use which.
 *
 * What the profile does: it decides which nominations reach this person first. A
 * claim about a domain they cover can be routed to them, and one that fits a
 * course they teach or a sentence they wrote is routed to them before others. It
 * decides nothing about the claim, and a benefit sentence is their own guidance,
 * not a University rule - the screen says so where the sentence is written.
 */

import { useCallback, useEffect, useState } from "react";
import { ApiError, type HodProfileApi } from "../api/client";
import type { HodProfile as Profile, StatementReading } from "../api/types";
import "./HodProfile.css";

function message(cause: unknown, fallback: string): string {
  if (!(cause instanceof ApiError)) return fallback;
  const detail = cause.detail as { message?: string } | null;
  return detail?.message ?? cause.message;
}

function Reading({
  reading,
  labels,
}: {
  reading: StatementReading;
  labels: Map<string, string>;
}) {
  const rows: [string, string[]][] = [
    ["Courses", reading.courses],
    ["Achievements", reading.achievements],
    ["Named", reading.credentials],
    ["Domains", reading.domains.map((key) => labels.get(key) ?? key.replace(/_/g, " "))],
  ];
  return (
    <div className="hod-reading">
      <p className="hod-reading__summary">{reading.summary}</p>
      {reading.english && <p className="hod-reading__english">“{reading.english}”</p>}
      <dl className="hod-reading__facts">
        {rows
          .filter(([, values]) => values.length > 0)
          .map(([label, values]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                {values.map((value) => (
                  <span key={value} className="hod-chip">
                    {value}
                  </span>
                ))}
              </dd>
            </div>
          ))}
        {reading.benefit_label && (
          <div>
            <dt>Benefit</dt>
            <dd>
              <span className="hod-chip hod-chip--benefit">{reading.benefit_label}</span>
            </dd>
          </div>
        )}
      </dl>
    </div>
  );
}

export function HodProfileEditor({ api, heading }: { api: HodProfileApi; heading?: string }) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [draft, setDraft] = useState("");
  const [preview, setPreview] = useState<StatementReading | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setProfile((await api.load(signal)).profile);
        setError(null);
      } catch (cause) {
        if (cause instanceof DOMException && cause.name === "AbortError") return;
        setError(message(cause, "Could not load the profile."));
      }
    },
    [api],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  async function run(work: () => Promise<{ profile: Profile } | void>): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      const result = await work();
      if (result && "profile" in result) setProfile(result.profile);
      return true;
    } catch (cause) {
      setError(message(cause, "That did not go through."));
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (!profile) {
    return (
      <section className="panel hod">
        {error ? <p className="notice notice--gap">{error}</p> : <p className="fineprint">Loading…</p>}
      </section>
    );
  }

  const chosen = new Set(profile.domains.map((item) => item.key));
  const labels = new Map(profile.domain_catalogue.map((item) => [item.key, item.label]));
  /* No limit unless the Internal Team sets one (PORTAL_HOD_CAPACITY): 0 is none. */
  const full = profile.capacity > 0 && profile.open >= profile.capacity;

  return (
    <section className="panel hod" aria-label="Routing profile">
      <header className="panel__head">
        <h2 className="panel__title">{heading ?? "My routing profile"}</h2>
        <span className={`chip ${full ? "chip--gap" : "chip--met"}`}>
          {profile.capacity > 0
            ? `${profile.open} of ${profile.capacity} open forms`
            : `${profile.open} open forms`}
        </span>
      </header>
      <p className="fineprint">
        {profile.name}
        {profile.department && ` · ${profile.department}`}. A claim in one of your subject
        areas can come to you; one that fits a course you teach, or a sentence you wrote, reaches
        you before others.
        {profile.capacity > 0 &&
          ` Past ${profile.capacity} open forms the next Head of Department in that subject area takes it.`}{" "}
        Your own students&rsquo; claims always come to you first.
      </p>
      {error && <p className="notice notice--gap">{error}</p>}

      <h3 className="hod__heading">Domains</h3>
      <div className="hod-domains" role="group" aria-label="Domains">
        {profile.domain_catalogue.map((option) => {
          const on = chosen.has(option.key);
          return (
            <button
              key={option.key}
              type="button"
              className={`hod-domain ${on ? "hod-domain--on" : ""}`}
              aria-pressed={on}
              disabled={busy}
              onClick={() => {
                const next = on
                  ? [...chosen].filter((key) => key !== option.key)
                  : [...chosen, option.key];
                void run(() => api.setDomains(next));
              }}
            >
              {option.label}
            </button>
          );
        })}
      </div>

      <h3 className="hod__heading">Courses taught</h3>
      {profile.courses.length === 0 && <p className="fineprint">No courses yet.</p>}
      <ul className="hod-list">
        {profile.courses.map((course) => (
          <li key={course.code} className="hod-list__row">
            <span>
              <b>{course.code}</b> {course.name}
            </span>
            <button
              type="button"
              className="button button--quiet"
              disabled={busy}
              onClick={() => void run(() => api.removeCourse(course.code))}
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
      <form
        className="hod-course-form"
        onSubmit={async (event) => {
          event.preventDefault();
          if (await run(() => api.addCourse(code, name))) {
            setCode("");
            setName("");
          }
        }}
      >
        <label>
          <span>Course ID</span>
          <input
            value={code}
            onChange={(event) => setCode(event.target.value)}
            placeholder="INT395"
            maxLength={16}
            required
          />
        </label>
        <label>
          <span>Course name</span>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Machine Learning"
            maxLength={120}
            required
          />
        </label>
        <button type="submit" className="button" disabled={busy}>
          Add course
        </button>
      </form>

      <h3 className="hod__heading">What an achievement is worth, in your words</h3>
      <p className="fineprint">
        Write it the way you would say it - Hindi, English or both. The system rewrites it in
        English and reads out the courses, achievements and benefit it names, so a matching
        nomination reaches you. This is your own guidance: it is not a University rule and it
        decides nothing.
      </p>
      <textarea
        className="hod-statement"
        rows={3}
        maxLength={1000}
        value={draft}
        placeholder="INT395 me agar student AWS ML certification ya ML ka patent laata hai to grade upgradation de sakte hai"
        onChange={(event) => {
          setDraft(event.target.value);
          setPreview(null);
        }}
      />
      <div className="hod-actions">
        <button
          type="button"
          className="button"
          disabled={busy || draft.trim().length < 10}
          onClick={() =>
            void run(async () => {
              setPreview((await api.previewStatement(draft)).reading);
            })
          }
        >
          {busy ? "Reading…" : "Let the system read it"}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={busy || !preview}
          onClick={async () => {
            if (await run(() => api.addStatement(draft))) {
              setDraft("");
              setPreview(null);
            }
          }}
        >
          Keep it
        </button>
      </div>
      {preview && <Reading reading={preview} labels={labels} />}

      <ul className="hod-list">
        {profile.statements.map((statement) => (
          <li key={statement.statement_id} className="hod-list__row hod-list__row--stack">
            <span className="hod-original">{statement.original}</span>
            <Reading reading={statement.reading} labels={labels} />
            <button
              type="button"
              className="button button--quiet"
              disabled={busy}
              onClick={() => void run(() => api.removeStatement(statement.statement_id))}
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
