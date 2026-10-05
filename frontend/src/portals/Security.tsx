/* What the server refused, for the Internal Team.
 *
 * Every refusal the server makes on its own - a wrong access code, a device locked
 * out, a flood of requests, an oversized upload, a request for a host this server
 * is not, a draft whose prepared content was changed in the browser - is written
 * to the security log (src/workflow/security_log.py). This panel reads it, so an
 * attack is visible while it is happening rather than reconstructed afterwards.
 *
 * An event names a network address and, at most, a pseudonymous handle. Never a
 * code, never a token, never what was typed into the login box. It is a fact about
 * a request, not a finding about a person, and it is shown to nobody but this desk.
 */

import { Bars } from "../components/Charts";
import { useCallback, useEffect, useState } from "react";
import { ApiError, listSecurityEvents } from "../api/client";
import type { SecurityEvent, SecurityEvents } from "../api/types";
import { whenMoment } from "./Shared";
import { plainDetail } from "../plain";
import "./Security.css";

/* Rows shown at a time: two hundred at once were ten screens of scrolling. */
const PAGE = 25;
const REFRESH_MS = 15_000;

/* Plain words for each kind of refusal. A kind this build does not know is shown
   as it is named, rather than hidden. */
const KIND_LABELS: Record<string, string> = {
  sign_in_failed: "Wrong password or setup code",
  account_registered: "A student created an account",
  password_set: "Password chosen with a setup code",
  sign_in_locked: "Device locked out of a login ID",
  sign_in_while_locked: "Sign-in tried while locked",
  account_locked: "Login ID locked everywhere",
  address_throttled: "One device trying many login IDs",
  staff_signed_in: "Staff sign-in",
  nomination_forwarded: "Nomination sent to another Head of Department",
  session_refused: "Expired or invalid sign-in",
  role_refused: "Tried to open another desk's page",
  draft_tampered: "Draft altered before it was sent",
  rate_limited: "Too many requests",
  body_too_large: "Upload or request too large",
  host_refused: "Came through an unknown web address",
  nomination_not_found: "Asked for a nomination that does not exist",
  report_downloaded: "Report downloaded",
  background_budget: "Background lookup held back (daily limit)",
};

function label(kind: string): string {
  return KIND_LABELS[kind] ?? kind.replace(/_/g, " ");
}

/* A severity as a bar's colour; the word is always written beside it. */
const SEVERITY_TONE: Record<string, string> = {
  info: "neutral",
  warning: "warning",
  critical: "critical",
};

export function SecurityPanel() {
  const [data, setData] = useState<SecurityEvents | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      setData(await listSecurityEvents(200, signal));
      setError(null);
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") return;
      setError(cause instanceof ApiError ? cause.message : "Could not load the security log.");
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

  const [showing, setShowing] = useState(PAGE);
  const events = data?.events ?? [];
  const critical = events.filter((event) => event.severity === "critical").length;

  return (
    <section className="security" aria-labelledby="security-title">
      <header className="security__head">
        <div>
          <h2 className="security__title" id="security-title">
            Security log
          </h2>
          <p className="security__sub">Staff sign-ins and everything the portal refused, newest first.</p>
        </div>
        <button type="button" className="btn" onClick={() => void load()}>
          Refresh
        </button>
      </header>

      {error && <p className="admin__error">{error}</p>}

      {data && (
        <div className="security__summary" aria-label="The last 24 hours">
          <p className="security__total">
            <b>{data.summary.by_kind.reduce((sum, row) => sum + row.total, 0)}</b> events in
            the last {data.summary.hours} hours
            {critical > 0 && (
              <span className="security__alarm">
                {critical} critical in the latest {events.length}
              </span>
            )}
          </p>
          <div className="security__charts">
            <div>
              <p className="viz-subhead">By kind</p>
              <Bars
                rows={[...data.summary.by_kind]
                  .sort((first, second) => second.total - first.total)
                  .map((row) => ({
                    key: `${row.kind}-${row.severity}`,
                    label: label(row.kind),
                    value: row.total,
                    tone: SEVERITY_TONE[row.severity] ?? "neutral",
                    note: `· ${row.severity === "info" ? "" : `${row.severity}, `}from ${row.clients} address${row.clients === 1 ? "" : "es"}`,
                  }))}
                emptyText="Nothing logged in this time."
              />
            </div>
            {data.summary.busiest_clients.length > 0 && (
              <div>
                <p className="viz-subhead">Busiest addresses</p>
                <Bars
                  rows={data.summary.busiest_clients.map((row) => ({
                    key: row.client,
                    label: row.client,
                    value: row.total,
                  }))}
                />
              </div>
            )}
          </div>
        </div>
      )}

      {data && events.length === 0 && (
        <p className="security__empty">Nothing logged yet.</p>
      )}

      <ol className="security__list">
        {events.slice(0, showing).map((event) => (
          <Row key={event.event_id} event={event} />
        ))}
      </ol>
      {events.length > showing && (
        <button type="button" className="btn security__more" onClick={() => setShowing(showing + PAGE)}>
          Show {Math.min(PAGE, events.length - showing)} more of {events.length - showing}
        </button>
      )}
    </section>
  );
}

function Row({ event }: { event: SecurityEvent }) {
  return (
    <li className={`security__row sev--${event.severity}`}>
      <span className="security__when">{whenMoment(event.at)}</span>
      <span className="security__kind">
        {label(event.kind)}
        {event.repeats > 1 && <b className="security__repeats">×{event.repeats}</b>}
      </span>
      <span className="security__client">{event.client || "—"}</span>
      <span className="security__detail" title={event.detail}>{plainDetail(event.detail)}</span>
    </li>
  );
}
