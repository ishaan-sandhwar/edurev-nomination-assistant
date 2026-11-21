/* The internal team's portal — maintaining the benefit catalogue.
 *
 * One tab per category plus an "All" tab, and add / edit / delete against
 * whichever is open. The counts on the tabs come from the server, so a category
 * nobody has filled in is visible as an empty tab rather than missing from the
 * list.
 *
 * Three things this screen does that a plain CRUD form would not:
 *
 * **It shows where a row came from.** Every benefit carries provenance —
 * transcribed from the Manual, or entered here by the team. A row claiming to be
 * published while naming no document is marked, because that is the shape a
 * mistake takes in a panel like this: somebody types a rule and it acquires the
 * authority of the printed page on the way in.
 *
 * **It says why a category is empty.** Three categories appear on the nomination
 * portal with no published criteria at all. Their tabs are empty and carry the
 * reason, rather than reading as work nobody has got to yet.
 *
 * **Delete is recoverable, and says so.** The server retires a row instead of
 * dropping it, because a nomination submitted last term was submitted against the
 * catalogue as it stood then. "Show retired" brings them back, and the confirm
 * step states that rather than implying a destruction that does not happen.
 *
 * Authorization is the server's. Every call here hits a route that requires the
 * admin role; this component drawing or not drawing a button is a courtesy.
 */

import { InfoButton } from "../components/InfoButton";
import { Overlay } from "../components/Overlay";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  benefitHistory,
  createBenefit,
  listAdminCategories,
  listBenefits,
  restoreBenefit,
  retireBenefit,
  seedCatalogue,
  updateBenefit,
} from "../api/client";
import { DiscoveryPanel } from "./Discovery";
import { PeoplePanel } from "./People";
import { RoutingPanel } from "./Routing";
import { SecurityPanel } from "./Security";
import { whenDay } from "./Shared";
import type {
  AdminCategory,
  Benefit,
  BenefitAudit,
  BenefitInput,
  BenefitProvenance,
} from "../api/types";
import { useLatest } from "../usePoll";
import { useBackStep } from "../backSteps";
import "./Admin.css";

const ALL = "__all__";

/* A catalogue row's source as the team reads it. Rows this project transcribed
   cite its transcription file ("criteria.md §8"); on the page that is the Manual. */
function plainSource(reference: string): string {
  return /criteria\.md/i.test(reference) ? "the Manual" : reference;
}

/* The Internal Team's page, one section at a time, chosen from the bar at the top.
   They were stacked one under another, so reaching routing or the security log
   meant scrolling past the whole catalogue. Every section stays mounted while
   hidden, so a half-filled form survives a switch. */
type Section = "catalogue" | "people" | "routing" | "discovery" | "security";

const SECTIONS: { key: Section; label: string }[] = [
  { key: "catalogue", label: "Benefit catalogue" },
  { key: "people", label: "People and access" },
  { key: "routing", label: "HoD routing" },
  { key: "discovery", label: "Verification methods" },
  { key: "security", label: "Security log" },
];

const EMPTY_FORM: BenefitInput = {
  category: "",
  title: "",
  description: "",
  criteria_summary: "",
  provenance: "admin_entered",
  source_reference: "",
};

export function AdminPortal({ subjectId }: { subjectId: string }) {
  const [section, setSection] = useState<Section>("catalogue");
  // The browser's Back from any other section returns to the catalogue.
  useBackStep(section !== "catalogue", () => setSection("catalogue"));
  const [categories, setCategories] = useState<AdminCategory[]>([]);
  const [active, setActive] = useState<string>(ALL);
  const [benefits, setBenefits] = useState<Benefit[]>([]);
  const [note, setNote] = useState("");
  const [includeRetired, setIncludeRetired] = useState(false);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);

  /* Which row is open for editing, which is asking to be deleted, and whose
     history is showing. Three separate pieces of state rather than one "mode",
     because they are genuinely independent — a reviewer can read history while a
     different row is mid-edit. */
  const [editing, setEditing] = useState<Benefit | null>(null);
  const [adding, setAdding] = useState(false);
  const [confirming, setConfirming] = useState<Benefit | null>(null);
  const [history, setHistory] = useState<{ id: string; entries: BenefitAudit[] } | null>(null);
  /* On a phone each benefit's text is cut to two lines; these are the ones opened. */
  const [opened, setOpened] = useState<Set<string>>(() => new Set());

  /* Nothing here commits state before its first await. The load effect below
     calls this directly, and setting state synchronously inside an effect starts
     a second render for no reason. "Loading" is raised by the event that causes
     the load — choosing a tab — which is where it belongs. */
  const refresh = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const [cats, list] = await Promise.all([
          listAdminCategories(signal),
          listBenefits(active === ALL ? null : active, includeRetired, signal),
        ]);
        setCategories(cats.categories);
        setBenefits(list.benefits);
        setNote(list.note);
        setError(null);
      } catch (cause) {
        if (cause instanceof DOMException && cause.name === "AbortError") return;
        setError(cause instanceof ApiError ? cause.message : "Could not load the catalogue.");
      } finally {
        setBusy(false);
      }
    },
    [active, includeRetired],
  );

  /* Switching tab or toggling retired both trigger a load, so both raise the
     loading state themselves rather than leaving the effect to do it. */
  const choose = useCallback((next: string) => {
    setBusy(true);
    setActive(next);
    setHistory(null);
  }, []);

  /* Read through `useLatest` — the same indirection `usePoll` uses — so the
     effect depends on what should actually retrigger a load (the open tab, the
     retired toggle) rather than on a callback whose identity changes with them.
     Depending on `refresh` directly would re-run this on every render that
     rebuilt it, and would commit state from inside the effect. */
  const latestRefresh = useLatest(refresh);

  useEffect(() => {
    const controller = new AbortController();
    void latestRefresh.current(controller.signal);
    return () => controller.abort();
  }, [latestRefresh, active, includeRetired]);

  const openCategory = useMemo(
    () => categories.find((item) => item.category === active) ?? null,
    [categories, active],
  );

  /* A flash message clears itself. Left on screen it becomes furniture, and the
     next action's confirmation is then indistinguishable from the last one's.
     Scheduled from the action that raised it rather than from an effect watching
     it: the timer belongs to the event, and an effect here would re-render the
     whole list every time a message appeared. */
  const raise = useCallback((message: string) => {
    setFlash(message);
    window.setTimeout(() => setFlash((current) => (current === message ? null : current)), 4000);
  }, []);

  async function guarded(work: () => Promise<string>): Promise<void> {
    setError(null);
    try {
      raise(await work());
      await refresh();
    } catch (cause) {
      if (cause instanceof ApiError) {
        setError(cause.message);
        return;
      }
      setError("That did not go through.");
    }
  }

  const totalActive = categories.reduce((sum, item) => sum + item.active_count, 0);
  const totalRetired = categories.reduce((sum, item) => sum + item.retired_count, 0);

  return (
    <div className="admin">
      <nav className="admin__sections" aria-label="Internal Team">
        {SECTIONS.map((item) => (
          <button
            key={item.key}
            type="button"
            className="admin__section"
            aria-current={section === item.key ? "page" : undefined}
            onClick={() => setSection(item.key)}
          >
            {item.label}
          </button>
        ))}
      </nav>

      <div hidden={section !== "catalogue"}>
        <header className="admin__head">
          <div>
            <h1 className="admin__title">
              Benefit catalogue
              <InfoButton
                title="Benefit catalogue"
                text="This catalogue is this system's own record of the scheme. Nothing here is written to UMS, and nothing here grants a benefit to any student - whether someone qualifies stays with the eligibility rules and the committee."
              />
            </h1>
            <p className="admin__sub">What EDU Revolution offers, per category.</p>
          </div>
          <div className="admin__headActions">
            <button
              type="button"
              className="btn btn--ghost"
              onClick={() =>
                void guarded(async () => {
                  const result = await seedCatalogue();
                  return result.note;
                })
              }
            >
              Fill from the Manual
            </button>
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => {
                setAdding(true);
                setEditing(null);
              }}
            >
              Add benefit
            </button>
          </div>
        </header>

        {flash && <p className="admin__flash">{flash}</p>}
        {error && <p className="admin__error">{error}</p>}

        <nav className="admin__tabs" aria-label="Categories">
          <button
            type="button"
            className={`tab ${active === ALL ? "tab--on" : ""}`}
            onClick={() => choose(ALL)}
          >
            All
            <span className="tab__count">{totalActive}</span>
          </button>
          {categories.map((item) => (
            <button
              key={item.category}
              type="button"
              className={`tab ${active === item.category ? "tab--on" : ""} ${
                item.active_count === 0 ? "tab--empty" : ""
              }`}
              onClick={() => choose(item.category)}
            >
              {item.label}
              <span className="tab__count">{item.active_count}</span>
            </button>
          ))}
        </nav>

        <div className="admin__toolbar">
          <label className="admin__toggle">
            <input
              type="checkbox"
              checked={includeRetired}
              onChange={(event) => {
                setBusy(true);
                setIncludeRetired(event.target.checked);
              }}
            />
            Show retired
            {totalRetired > 0 && <span className="admin__toggleCount">{totalRetired}</span>}
          </label>
          <span className="admin__count">
            {busy ? "Loading…" : `${benefits.length} benefit${benefits.length === 1 ? "" : "s"}`}
          </span>
        </div>

        {(adding || editing) && (
          <BenefitForm
            /* Keyed by the row being edited, so switching from one benefit's Update
               to another's remounts the form with the new values. Syncing them in an
               effect instead would render once with the previous row's text under
               the new row's heading. */
            key={editing?.benefit_id ?? "new"}
            initial={
              editing
                ? {
                    category: editing.category,
                    title: editing.title,
                    description: editing.description,
                    criteria_summary: editing.criteria_summary,
                    provenance: editing.provenance,
                    source_reference: editing.source_reference,
                  }
                : { ...EMPTY_FORM, category: active === ALL ? "revenue_generation" : active }
            }
            categories={categories}
            editing={Boolean(editing)}
            onCancel={() => {
              setAdding(false);
              setEditing(null);
            }}
            onSave={(body, reason) =>
              guarded(async () => {
                if (editing) {
                  await updateBenefit(editing.benefit_id, { ...body, reason });
                  setEditing(null);
                  return "Saved.";
                }
                await createBenefit(body);
                setAdding(false);
                return "Benefit added.";
              })
            }
          />
        )}

        {openCategory?.note && (
          <p className="admin__gap">
            <strong>{openCategory.label}.</strong> {openCategory.note}
          </p>
        )}
        {!openCategory?.note && note && <p className="admin__gap">{note}</p>}

        {!busy && benefits.length === 0 && !openCategory?.note && (
          <p className="admin__empty">
            Nothing in this category yet. <em>Add benefit</em> puts one here, or{" "}
            <em>Fill from the Manual</em> fills every empty category from the published
            rules.
          </p>
        )}

        <ul className="admin__list">
          {benefits.map((item) => (
            <li
              key={item.benefit_id}
              className={`benefit ${item.is_active ? "" : "benefit--retired"} ${opened.has(item.benefit_id) ? "benefit--open" : ""}`}
            >
              <div className="benefit__head">
                <h2 className="benefit__title">{item.title}</h2>
                <div className="benefit__tags">
                  {!item.is_active && <span className="pill pill--retired">Retired</span>}
                  <span
                    className={`pill ${
                      item.provenance === "published" ? "pill--published" : "pill--entered"
                    }`}
                  >
                    {item.provenance === "published" ? "Published" : "Team entry"}
                  </span>
                  {item.needs_source && (
                    <span className="pill pill--warn" title="Marked published but names no document">
                      No source named
                    </span>
                  )}
                </div>
              </div>

              {item.description && <p className="benefit__desc">{item.description}</p>}
              {item.criteria_summary && (
                <p className="benefit__criteria">{item.criteria_summary}</p>
              )}
              {(item.description || item.criteria_summary) && (
                <button
                  type="button"
                  className="linkish benefit__toggle"
                  onClick={() =>
                    setOpened((prior) => {
                      const next = new Set(prior);
                      if (next.has(item.benefit_id)) next.delete(item.benefit_id);
                      else next.add(item.benefit_id);
                      return next;
                    })
                  }
                >
                  {opened.has(item.benefit_id) ? "Show less" : "Show the criteria"}
                </button>
              )}

              <div className="benefit__foot">
                <span className="benefit__meta">
                  {categories.find((c) => c.category === item.category)?.label ?? item.category}
                  {item.source_reference && <> · {plainSource(item.source_reference)}</>} · updated{" "}
                  {whenDay(item.updated_at)}
                </span>
                <div className="benefit__actions">
                  <button
                    type="button"
                    className="btn btn--small"
                    onClick={() =>
                      void (async () => {
                        if (history?.id === item.benefit_id) {
                          setHistory(null);
                          return;
                        }
                        const result = await benefitHistory(item.benefit_id);
                        setHistory({ id: item.benefit_id, entries: result.history });
                      })()
                    }
                  >
                    History
                  </button>
                  {item.is_active ? (
                    <>
                      <button
                        type="button"
                        className="btn btn--small"
                        onClick={() => {
                          setEditing(item);
                          setAdding(false);
                        }}
                      >
                        Update
                      </button>
                      <button
                        type="button"
                        className="btn btn--small btn--danger"
                        onClick={() => setConfirming(item)}
                      >
                        Delete
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="btn btn--small"
                      onClick={() =>
                        void guarded(async () => {
                          await restoreBenefit(item.benefit_id);
                          return "Restored to the catalogue.";
                        })
                      }
                    >
                      Restore
                    </button>
                  )}
                </div>
              </div>

              {history?.id === item.benefit_id && (
                <ol className="trail">
                  {history.entries.length === 0 && <li className="trail__row">No changes recorded.</li>}
                  {history.entries.map((entry) => (
                    <li key={entry.audit_id} className="trail__row">
                      <span className="trail__what">
                        {entry.action}
                        {entry.field_changed && <> · {entry.field_changed}</>}
                      </span>
                      {entry.field_changed && (
                        <span className="trail__diff">
                          <s>{entry.before || "—"}</s> → {entry.after || "—"}
                        </span>
                      )}
                      {entry.reason && <span className="trail__why">{entry.reason}</span>}
                      <span className="trail__who">
                        {entry.actor_id} · {whenDay(entry.at)}
                      </span>
                    </li>
                  ))}
                </ol>
              )}
            </li>
          ))}
        </ul>
      </div>

      <div hidden={section !== "people"}>
        <PeoplePanel subjectId={subjectId} />
      </div>
      <div hidden={section !== "routing"}>
        <RoutingPanel />
      </div>
      <div hidden={section !== "discovery"}>
        <DiscoveryPanel />
      </div>
      <div hidden={section !== "security"}>
        <SecurityPanel />
      </div>

      {confirming && (
        <ConfirmDelete
          benefit={confirming}
          onCancel={() => setConfirming(null)}
          onConfirm={(reason) =>
            guarded(async () => {
              await retireBenefit(confirming.benefit_id, reason);
              setConfirming(null);
              return "Removed from the catalogue. It can be restored from “Show retired”.";
            })
          }
        />
      )}
    </div>
  );
}

/* -------------------------------------------------------------------- the form */

function BenefitForm({
  initial,
  categories,
  editing,
  onCancel,
  onSave,
}: {
  initial: BenefitInput;
  categories: AdminCategory[];
  editing: boolean;
  onCancel: () => void;
  onSave: (body: BenefitInput, reason: string) => void;
}) {
  const [form, setForm] = useState<BenefitInput>(initial);
  const [reason, setReason] = useState("");

  function set<K extends keyof BenefitInput>(key: K, value: BenefitInput[K]): void {
    setForm((current) => ({ ...current, [key]: value }));
  }

  return (
    <form
      className="form"
      onSubmit={(event) => {
        event.preventDefault();
        onSave(form, reason);
      }}
    >
      <h2 className="form__title">{editing ? "Update benefit" : "Add benefit"}</h2>

      <div className="form__grid">
        <label className="field">
          <span className="field__label">Category</span>
          <select
            className="field__input"
            value={form.category}
            onChange={(event) => set("category", event.target.value)}
          >
            {categories.map((item) => (
              <option key={item.category} value={item.category}>
                {item.label}
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span className="field__label">Provenance</span>
          <select
            className="field__input"
            value={form.provenance}
            onChange={(event) => set("provenance", event.target.value as BenefitProvenance)}
            disabled={editing}
          >
            <option value="admin_entered">Team entry</option>
            <option value="published">Published in the Manual or Cheat Sheet</option>
          </select>
          <span className="field__hint">
            {form.provenance === "published"
              ? "Name the document below. A published claim with no source is flagged."
              : "Added by the internal team, not transcribed from a published document."}
          </span>
        </label>
      </div>

      <label className="field">
        <span className="field__label">Title</span>
        <input
          className="field__input"
          value={form.title}
          maxLength={160}
          required
          onChange={(event) => set("title", event.target.value)}
          placeholder="1 CA equivalence in 1 course"
        />
      </label>

      <label className="field">
        <span className="field__label">Description</span>
        <textarea
          className="field__input"
          rows={2}
          maxLength={2000}
          value={form.description}
          onChange={(event) => set("description", event.target.value)}
          placeholder="What the student receives."
        />
      </label>

      <label className="field">
        <span className="field__label">Criteria</span>
        <textarea
          className="field__input"
          rows={3}
          maxLength={2000}
          value={form.criteria_summary}
          onChange={(event) => set("criteria_summary", event.target.value)}
          placeholder="What a student has to meet to be considered."
        />
      </label>

      <label className="field">
        <span className="field__label">Source reference</span>
        <input
          className="field__input"
          value={form.source_reference}
          maxLength={160}
          onChange={(event) => set("source_reference", event.target.value)}
          placeholder="e.g. Manual, page 7"
        />
      </label>

      {editing && (
        <label className="field">
          <span className="field__label">Reason for the change</span>
          <input
            className="field__input"
            value={reason}
            maxLength={500}
            onChange={(event) => setReason(event.target.value)}
            placeholder="Recorded in this benefit's history. Optional."
          />
        </label>
      )}

      <div className="form__actions">
        <button type="button" className="btn btn--ghost" onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className="btn btn--primary">
          {editing ? "Save changes" : "Add to catalogue"}
        </button>
      </div>
    </form>
  );
}

/* ------------------------------------------------------------------- deleting */

function ConfirmDelete({
  benefit,
  onCancel,
  onConfirm,
}: {
  benefit: Benefit;
  onCancel: () => void;
  onConfirm: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");

  return (
    <Overlay open onClose={onCancel} title={<>Remove &ldquo;{benefit.title}&rdquo;?</>} size="sm">
        <p className="sheet__body">
          It leaves the active catalogue and stops being offered. The record is kept
          so that nominations already submitted against it still resolve, and{" "}
          <em>Show retired</em> brings it back.
        </p>
        <label className="field">
          <span className="field__label">Reason</span>
          <input
            className="field__input"
            value={reason}
            maxLength={500}
            autoFocus
            onChange={(event) => setReason(event.target.value)}
            placeholder="Recorded in this benefit's history. Optional."
          />
        </label>
        <div className="form__actions">
          <button type="button" className="btn btn--ghost" onClick={onCancel}>
            Keep it
          </button>
          <button type="button" className="btn btn--danger" onClick={() => onConfirm(reason)}>
            Remove from catalogue
          </button>
        </div>
    </Overlay>
  );
}
