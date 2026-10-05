/* Heads of Department and routing, for the Internal Team.
 *
 * Three things on one panel. Every Head of Department with the domains they cover
 * and how many open forms they hold against the limit; what is waiting because
 * everyone in its domain is full; and each student's own Head of Department,
 * which is what routes an admit card or a score card. A profile can be edited
 * here on a Head of Department's behalf - the same editor they use themselves.
 *
 * Counts and domains only. The Internal Team takes no part in the nomination
 * workflow, so it is shown how much is where, never whose claims they are.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  adminProfileApi,
  fetchRoutingOverview,
  listAccounts,
  setAllocation,
} from "../api/client";
import type { Account, RoutingOverview } from "../api/types";
import { HodProfileEditor } from "./HodProfile";
import { whenMoment } from "./Shared";
import "./Routing.css";

const REFRESH_MS = 20_000;

export function RoutingPanel() {
  const [overview, setOverview] = useState<RoutingOverview | null>(null);
  const [students, setStudents] = useState<Account[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [student, setStudent] = useState("");
  const [hod, setHod] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const [routing, accounts] = await Promise.all([
        fetchRoutingOverview(signal),
        listAccounts(signal),
      ]);
      setOverview(routing);
      setStudents(accounts.accounts.filter((account) => account.role === "student"));
      setError(null);
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") return;
      setError(cause instanceof ApiError ? cause.message : "Could not load routing.");
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    const timer = window.setInterval(() => void load(controller.signal), REFRESH_MS);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, [load]);

  const allocatedTo = useMemo(
    () =>
      new Map((overview?.allocations ?? []).map((row) => [row.student_login_id, row] as const)),
    [overview],
  );
  const editorApi = useMemo(() => (editing ? adminProfileApi(editing) : null), [editing]);

  async function allocate(clear = false): Promise<void> {
    setError(null);
    setFlash(null);
    try {
      await setAllocation(student, clear ? null : hod);
      setFlash(
        clear
          ? `${student} no longer has an allocated Head of Department.`
          : `${student} is allocated to ${overview?.hods.find((row) => row.login_id === hod)?.name ?? hod}.`,
      );
      await load();
    } catch (cause) {
      const detail = cause instanceof ApiError ? (cause.detail as { message?: string } | null) : null;
      setError(detail?.message ?? (cause instanceof ApiError ? cause.message : "Not saved."));
    }
  }

  const waitingByDomain = useMemo(() => {
    const counts = new Map<string, { label: string; count: number; oldest: string }>();
    for (const row of overview?.waiting ?? []) {
      const held = counts.get(row.domain) ?? { label: row.domain_label, count: 0, oldest: row.since };
      held.count += 1;
      if (row.since < held.oldest) held.oldest = row.since;
      counts.set(row.domain, held);
    }
    return [...counts.values()];
  }, [overview]);

  return (
    <section className="routing" aria-labelledby="routing-title">
      <header className="routing__head">
        <div>
          <h2 className="routing__title" id="routing-title">
            Heads of Department and routing
          </h2>
          <p className="routing__sub">
            A submitted nomination goes to one Head of Department: a student&rsquo;s own for an
            admit card or score card; otherwise one covering its subject area - their own whenever
            they cover it, else the best fit
            {overview?.capacity
              ? `, at most ${overview.capacity} open forms each. When everyone in a subject area is full it waits here and moves on its own.`
              : ". There is no limit on how many one Head of Department holds."}
          </p>
        </div>
        <button type="button" className="btn" onClick={() => void load()}>
          Refresh
        </button>
      </header>

      {flash && <p className="admin__flash">{flash}</p>}
      {error && <p className="admin__error">{error}</p>}

      {overview && (
        <p className="routing__totals">
          <span>{overview.hods.filter((row) => row.active).length} Heads of Department</span>
          <span>{overview.waiting.length} waiting</span>
          <span>{overview.pool} with the whole Committee</span>
        </p>
      )}

      {waitingByDomain.length > 0 && (
        <ul className="routing__waiting">
          {waitingByDomain.map((row) => (
            <li key={row.label}>
              <b>{row.count}</b> waiting in {row.label} · oldest {whenMoment(row.oldest)}
            </li>
          ))}
        </ul>
      )}

      <ul className="routing__hods">
        {(overview?.hods ?? []).map((row) => (
          <li key={row.login_id} className={`routing__hod ${row.active ? "" : "routing__hod--off"}`}>
            <div className="routing__hod-main">
              <b>{row.name}</b>
              <span className="routing__login">{row.login_id}</span>
              {!row.active && <span className="routing__off">disabled</span>}
            </div>
            <div className="routing__domains">
              {row.domains.length === 0 ? (
                <span className="routing__none">No domains yet - routed only their own students</span>
              ) : (
                row.domains.map((domain) => (
                  <span key={domain.key} className="routing__domain">
                    {domain.label}
                  </span>
                ))
              )}
            </div>
            <div className="routing__load">
              <span
                className={
                  overview?.capacity && row.open >= overview.capacity ? "routing__full" : ""
                }
              >
                {overview?.capacity ? `${row.open} / ${overview.capacity} open` : `${row.open} open`}
              </span>
              <span>{row.courses.length} courses</span>
              <span>{row.statements.length} notes</span>
              <button
                type="button"
                className="btn"
                onClick={() => setEditing(editing === row.login_id ? null : row.login_id)}
              >
                {editing === row.login_id ? "Close" : "Edit profile"}
              </button>
            </div>
          </li>
        ))}
        {overview && overview.hods.length === 0 && (
          <li className="routing__none">
            No Head of Department accounts yet. Add a Standing Committee member with the
            designation &ldquo;Head of Department&rdquo; under People and access.
          </li>
        )}
      </ul>

      {editorApi && editing && (
        <HodProfileEditor
          key={editing}
          api={editorApi}
          heading={`Routing profile - ${overview?.hods.find((row) => row.login_id === editing)?.name ?? editing}`}
        />
      )}

      <h3 className="routing__subhead">A student&rsquo;s own Head of Department</h3>
      <form
        className="routing__allocate"
        onSubmit={(event) => {
          event.preventDefault();
          void allocate();
        }}
      >
        <label>
          <span>Student</span>
          <select value={student} onChange={(event) => setStudent(event.target.value)} required>
            <option value="">Choose a student</option>
            {students.map((account) => (
              <option key={account.login_id} value={account.login_id}>
                {account.display_name} ({account.login_id})
                {allocatedTo.get(account.login_id)
                  ? ` - now ${allocatedTo.get(account.login_id)?.hod_name}`
                  : ""}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>Head of Department</span>
          <select value={hod} onChange={(event) => setHod(event.target.value)} required>
            <option value="">Choose a Head of Department</option>
            {(overview?.hods ?? [])
              .filter((row) => row.active)
              .map((row) => (
                <option key={row.login_id} value={row.login_id}>
                  {row.name} ({row.login_id})
                </option>
              ))}
          </select>
        </label>
        <div className="routing__allocate-actions">
          <button type="submit" className="btn btn--primary" disabled={!student || !hod}>
            Allocate
          </button>
          <button
            type="button"
            className="btn"
            disabled={!student || !allocatedTo.get(student)}
            onClick={() => void allocate(true)}
          >
            Clear
          </button>
        </div>
      </form>
    </section>
  );
}
