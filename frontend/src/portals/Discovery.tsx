/* Verification methods the discovery agent found, for the Internal Team to judge.
 *
 * The agent researches an issuer the registry does not know: from the address a
 * certificate's QR code carries, or by searching when there is none. It writes a
 * recipe, runs it once with an identifier that cannot exist, and - only where it
 * is allowed - once with the real one. What it finds lands here and confirms
 * nothing until someone approves it.
 *
 * Three things this screen is careful about.
 *
 * **The control run is the headline.** A portal that shows a name for a made-up
 * identifier repeats what it is given, and a name on it proves nothing. That line
 * is shown first on every card, and approval is refused - here and on the server -
 * for a recipe that failed it.
 *
 * **Approval is a deliberate act.** It needs a reason and a confirming press, and
 * the server refuses a review sent without confirm=true (design rules §2, rule 6).
 *
 * **Nothing about the student appears.** Runs carry whether a name was read, never
 * which name; the identifier used is never stored.
 */

import { useCallback, useEffect, useState } from "react";
import { ApiError, listDiscovered, reviewDiscovered, runDiscovery } from "../api/client";
import type {
  DiscoveredRecipe,
  DiscoveredStatus,
  DiscoveryList,
  DiscoveryRun,
  DiscoveryRunInput,
  DiscoveryRunResult,
} from "../api/types";
import { whenDay } from "./Shared";
import { safeHref } from "../api/links";
import "./Discovery.css";

const STATUS_LABEL: Record<DiscoveredStatus, string> = {
  candidate: "Waiting for approval",
  needs_person: "Needs a person",
  approved: "Approved",
  rejected: "Rejected",
};

const EMPTY_RUN: DiscoveryRunInput = {
  issuer_name: "",
  qr_url: "",
  certificate_id: "",
  candidate_name: "",
};

function controlLine(run: DiscoveryRun | null): { text: string; tone: "met" | "gap" | "unknown" } {
  if (!run) return { text: "No control run — the agent stopped before testing.", tone: "unknown" };
  if (run.error) return { text: `Control run could not finish: ${run.error}.`, tone: "unknown" };
  if (!run.on_portal_domain) return { text: "Control run ended off the portal's domain.", tone: "gap" };
  if (run.names_holder) {
    return {
      text: "The page showed the name for a made-up identifier — it repeats what it is given.",
      tone: "gap",
    };
  }
  return { text: "Made-up identifier: no name shown. The page is not an echo.", tone: "met" };
}

function realLine(run: DiscoveryRun | null): { text: string; tone: "met" | "gap" | "unknown" } {
  if (!run) return { text: "Real identifier not sent.", tone: "unknown" };
  if (run.error) return { text: `Real run could not finish: ${run.error}.`, tone: "unknown" };
  if (run.names_holder) return { text: "Real identifier: the holder's name was read.", tone: "met" };
  return { text: "Real identifier: the portal answered without the holder's name.", tone: "unknown" };
}

function sourceLabel(source: string): string {
  if (source === "qr") return "from the certificate's QR code";
  if (source === "search") return "found by search";
  return "no portal found";
}

function RecipeCard({
  item,
  onReview,
}: {
  item: DiscoveredRecipe;
  onReview: (item: DiscoveredRecipe, approve: boolean) => void;
}) {
  const control = controlLine(item.control);
  const real = realLine(item.positive);
  const open = item.status === "candidate" || item.status === "needs_person";
  const approvable = open && item.recipe !== null && control.tone === "met";

  return (
    <li className="disc__card" data-status={item.status}>
      <div className="disc__cardHead">
        <div>
          <h3 className="disc__issuer">{item.issuer_name || "Issuer not named"}</h3>
          <p className="disc__where">
            {item.portal_domain ? (
              <a href={safeHref(item.portal_url)} target="_blank" rel="noopener noreferrer">
                {item.portal_domain}
              </a>
            ) : (
              "—"
            )}{" "}
            · {sourceLabel(item.source)} · {whenDay(item.created_at)}
          </p>
        </div>
        <span className={`disc__status disc__status--${item.status}`}>{STATUS_LABEL[item.status]}</span>
      </div>

      <ul className="disc__evidence">
        <li className={`disc__line disc__line--${control.tone}`}>{control.text}</li>
        <li className={`disc__line disc__line--${real.tone}`}>{real.text}</li>
      </ul>

      {item.notes.length > 0 && (
        <ul className="disc__notes">
          {item.notes.map((note, index) => (
            <li key={index}>{note}</li>
          ))}
        </ul>
      )}

      {item.recipe && (
        <details className="disc__recipe">
          <summary>
            {item.recipe.kind === "url" ? "Address recipe" : "Form recipe"} · written by{" "}
            {item.synthesizer.replace("model:", "")}
          </summary>
          <dl>
            {item.recipe.kind === "url" ? (
              <>
                <dt>Address</dt>
                <dd>
                  <code>{item.recipe.url_template}</code>
                </dd>
              </>
            ) : (
              <>
                <dt>Identifier field</dt>
                <dd>
                  <code>{item.recipe.input_selector}</code>
                </dd>
                {item.recipe.name_selector && (
                  <>
                    <dt>Name field</dt>
                    <dd>
                      <code>{item.recipe.name_selector}</code>
                    </dd>
                  </>
                )}
                <dt>Submit</dt>
                <dd>
                  <code>{item.recipe.submit_selector || "press Enter"}</code>
                </dd>
              </>
            )}
            <dt>Answer read from</dt>
            <dd>
              <code>{item.recipe.result_selector || "the whole page"}</code>
            </dd>
          </dl>
          {item.recipe.rationale && <p className="disc__why">{item.recipe.rationale}</p>}
        </details>
      )}

      {item.reviewed_at && (
        <p className="disc__reviewed">
          {STATUS_LABEL[item.status]} by {item.reviewed_by} on {whenDay(item.reviewed_at)}
          {item.review_reason ? ` — “${item.review_reason}”` : ""}
        </p>
      )}

      {open && (
        <div className="disc__actions">
          <button
            type="button"
            className="btn btn--primary btn--small"
            disabled={!approvable}
            title={approvable ? "" : "Only a recipe whose control run passed can be approved."}
            onClick={() => onReview(item, true)}
          >
            Approve
          </button>
          <button type="button" className="btn btn--ghost btn--small" onClick={() => onReview(item, false)}>
            Reject
          </button>
        </div>
      )}
    </li>
  );
}

function ConfirmReview({
  item,
  approve,
  onCancel,
  onConfirm,
}: {
  item: DiscoveredRecipe;
  approve: boolean;
  onCancel: () => void;
  onConfirm: (reason: string) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [checked, setChecked] = useState(false);
  const [sending, setSending] = useState(false);
  const ready = reason.trim().length > 0 && (!approve || checked);

  return (
    <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="disc-confirm-title">
      <div className="sheet__card">
        <h2 className="sheet__title" id="disc-confirm-title">
          {approve ? "Approve" : "Reject"} the method for {item.issuer_name}?
        </h2>
        <p className="sheet__body">
          {approve
            ? `Approving trusts ${item.portal_domain} to confirm every later certificate from exactly “${item.issuer_name}”.`
            : "Rejecting keeps the record, and the agent's finding is never used."}
        </p>
        {approve && (
          <label className="disc__check">
            <input
              id="disc-confirm-owner"
              type="checkbox"
              checked={checked}
              onChange={(event) => setChecked(event.target.checked)}
            />
            I checked that {item.portal_domain} belongs to {item.issuer_name}.
          </label>
        )}
        <label className="disc__field" htmlFor="disc-confirm-reason">
          Reason
          <textarea
            id="disc-confirm-reason"
            rows={2}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder={approve ? "e.g. linked from the issuer's own homepage" : "e.g. aggregator site"}
          />
        </label>
        <div className="form__actions">
          <button type="button" className="btn btn--ghost" onClick={onCancel} disabled={sending}>
            Cancel
          </button>
          <button
            type="button"
            className={`btn ${approve ? "btn--primary" : "btn--danger"}`}
            disabled={!ready || sending}
            onClick={() => {
              setSending(true);
              void onConfirm(reason).finally(() => setSending(false));
            }}
          >
            {approve ? "Approve method" : "Reject method"}
          </button>
        </div>
      </div>
    </div>
  );
}

export function DiscoveryPanel() {
  const [list, setList] = useState<DiscoveryList | null>(null);
  const [form, setForm] = useState<DiscoveryRunInput>(EMPTY_RUN);
  const [running, setRunning] = useState(false);
  const [lastRun, setLastRun] = useState<DiscoveryRunResult | null>(null);
  const [reviewing, setReviewing] = useState<{ item: DiscoveredRecipe; approve: boolean } | null>(null);
  const [error, setError] = useState("");

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      setList(await listDiscovered(signal));
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") return;
      setError(cause instanceof ApiError ? cause.message : "The list could not be loaded.");
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  const canRun = (form.issuer_name.trim() || form.qr_url.trim()) && !running;

  async function research() {
    setRunning(true);
    setError("");
    setLastRun(null);
    try {
      setLastRun(await runDiscovery(form));
      await refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "The research run failed.");
    } finally {
      setRunning(false);
    }
  }

  const set = (key: keyof DiscoveryRunInput) => (event: React.ChangeEvent<HTMLInputElement>) =>
    setForm({ ...form, [key]: event.target.value });

  return (
    <section className="disc" aria-labelledby="disc-title">
      <header className="disc__head">
        <div>
          <h2 className="disc__title" id="disc-title">
            Verification methods
          </h2>
          <p className="disc__sub">
            For issuers the registry does not know. The agent finds and tests a method; nothing it
            finds confirms a certificate until it is approved here.
          </p>
        </div>
        {list && (
          <div className="disc__capabilities">
            <span className={`disc__cap disc__cap--${list.search_configured ? "on" : "off"}`}>
              Web search {list.search_configured ? "on" : "off"}
            </span>
            <span className={`disc__cap disc__cap--${list.model_configured ? "on" : "off"}`}>
              Model {list.model_configured ? "on" : "off — rules only"}
            </span>
          </div>
        )}
      </header>

      <form
        className="disc__form"
        onSubmit={(event) => {
          event.preventDefault();
          if (canRun) void research();
        }}
      >
        <label htmlFor="disc-issuer">
          Issuer <span className="disc__hint">or give a QR address</span>
          <input id="disc-issuer" value={form.issuer_name} onChange={set("issuer_name")} placeholder="e.g. DeepLearning.AI" />
        </label>
        <label htmlFor="disc-qr">
          QR code address <span className="disc__hint">skips the search</span>
          <input id="disc-qr" value={form.qr_url} onChange={set("qr_url")} placeholder="https://…" inputMode="url" />
        </label>
        <label htmlFor="disc-id">
          Certificate identifier <span className="disc__hint">optional</span>
          <input id="disc-id" value={form.certificate_id} onChange={set("certificate_id")} />
        </label>
        <label htmlFor="disc-name">
          Holder&rsquo;s name <span className="disc__hint">optional</span>
          <input id="disc-name" value={form.candidate_name} onChange={set("candidate_name")} />
        </label>
        <button type="submit" className="btn btn--primary" disabled={!canRun}>
          {running ? "Researching…" : "Research this issuer"}
        </button>
      </form>

      {error && <p className="admin__error">{error}</p>}

      {lastRun && (
        <div className="disc__last" aria-live="polite">
          <p className="disc__lastHead">
            Last run · {lastRun.entry === "qr" ? "started from the QR address" : "started with a search"} ·{" "}
            {lastRun.status.replace("_", " ")}
          </p>
          <ol>
            {lastRun.notes.map((note, index) => (
              <li key={index}>{note}</li>
            ))}
          </ol>
        </div>
      )}

      {list && list.recipes.length === 0 && (
        <p className="admin__empty">No issuer has been researched yet.</p>
      )}
      {list && list.recipes.length > 0 && (
        <ul className="disc__list">
          {list.recipes.map((item) => (
            <RecipeCard key={item.id} item={item} onReview={(target, approve) => setReviewing({ item: target, approve })} />
          ))}
        </ul>
      )}

      {reviewing && (
        <ConfirmReview
          item={reviewing.item}
          approve={reviewing.approve}
          onCancel={() => setReviewing(null)}
          onConfirm={async (reason) => {
            try {
              await reviewDiscovered(reviewing.item.id, reviewing.approve, reason);
              setReviewing(null);
              await refresh();
            } catch (cause) {
              setError(cause instanceof ApiError ? cause.message : "The review could not be recorded.");
              setReviewing(null);
            }
          }}
        />
      )}
    </section>
  );
}
