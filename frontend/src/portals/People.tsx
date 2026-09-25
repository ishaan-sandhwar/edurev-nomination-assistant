/* People and access: who may sign in to which desk.
 *
 * Students create their own accounts on the sign-in page. Every other desk is
 * added here: the server makes the account and a one-time setup code, shown once
 * in the sheet below, and the person uses the code on the sign-in page to choose
 * their password. Resetting an account clears its password and issues a new code,
 * which is how a forgotten password is replaced. Nothing - this panel included -
 * can read a code or a password back.
 *
 * Role and category are fixed on an account. A new desk is a new account, so the
 * history of what someone decided keeps meaning what it meant.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  createAccount,
  issueNewCode,
  listAccounts,
  setAccountActive,
  updateAccount,
} from "../api/client";
import type { Account, AccountInput, AccountList, IssuedCode, Role } from "../api/types";
import "./People.css";

type Desk = "all" | Role;

const DESKS: { id: Desk; label: string }[] = [
  { id: "all", label: "Everyone" },
  { id: "student", label: "Students" },
  { id: "committee", label: "Standing Committee" },
  { id: "incharge", label: "Category Incharges" },
  { id: "hos", label: "Heads of School" },
  { id: "cos", label: "Coordinators of School" },
  { id: "admin", label: "Internal Team" },
];

const ROLE_CHOICES: { id: Role; label: string }[] = [
  { id: "student", label: "Student" },
  { id: "committee", label: "Head of Department or Committee member" },
  { id: "incharge", label: "Category Incharge" },
  { id: "hos", label: "Head of School" },
  { id: "cos", label: "Coordinator of School" },
  { id: "admin", label: "Internal Team" },
];

/* Which tab on the sign-in page each desk uses, for the setup-code sheet. */
const SIGN_IN_TABS: Record<Role, string> = {
  student: "Student",
  committee: "HoD",
  incharge: "Incharge",
  hos: "HoS",
  cos: "CoS",
  admin: "Internal Team",
};

type Pending = { account: Account; kind: "code" | "disable" | "enable" };

export function PeoplePanel({ subjectId }: { subjectId: string }) {
  const [list, setList] = useState<AccountList | null>(null);
  const [desk, setDesk] = useState<Desk>("all");
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Account | null>(null);
  const [issued, setIssued] = useState<IssuedCode | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      setList(await listAccounts(signal));
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") return;
      setError(cause instanceof ApiError ? cause.message : "Could not load the accounts.");
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const shown = useMemo(
    () => (list?.accounts ?? []).filter((item) => desk === "all" || item.role === desk),
    [list, desk],
  );

  async function guarded(work: () => Promise<string | null>): Promise<boolean> {
    setError(null);
    setFlash(null);
    try {
      const message = await work();
      if (message) setFlash(message);
      await load();
      return true;
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That did not go through.");
      return false;
    }
  }

  async function confirmPending(): Promise<void> {
    if (!pending) return;
    const { account, kind } = pending;
    const done = await guarded(async () => {
      if (kind === "code") {
        setIssued(await issueNewCode(account.login_id));
        return null;
      }
      await setAccountActive(account.login_id, kind === "enable");
      return kind === "enable"
        ? `${account.display_name} can sign in again.`
        : `${account.display_name} is disabled and has been signed out.`;
    });
    if (done) setPending(null);
  }

  return (
    <section className="people" aria-labelledby="people-title">
      <header className="people__head">
        <div>
          <h2 className="people__title" id="people-title">
            People and access
          </h2>
          <p className="people__sub">
            Who may sign in, and to which desk. Students create their own accounts; everyone
            else is added here and gets a one-time setup code to choose their password.
            Nobody, the Internal Team included, can read a code or a password back.
          </p>
        </div>
        <button
          type="button"
          className="btn btn--primary"
          onClick={() => {
            setAdding(true);
            setEditing(null);
          }}
        >
          Add a person
        </button>
      </header>

      {flash && <p className="admin__flash">{flash}</p>}
      {error && <p className="admin__error">{error}</p>}

      {(adding || editing) && list && (
        <AccountForm
          key={editing?.login_id ?? "new"}
          editing={editing}
          designations={list.committee_designations}
          categories={list.categories}
          onCancel={() => {
            setAdding(false);
            setEditing(null);
          }}
          onSave={(body) =>
            guarded(async () => {
              if (editing) {
                await updateAccount(editing.login_id, {
                  display_name: body.display_name,
                  designation: body.role === "committee" ? body.designation : undefined,
                  department: body.department,
                });
                setEditing(null);
                return `Saved ${body.display_name}.`;
              }
              setIssued(await createAccount(body));
              setAdding(false);
              return null;
            })
          }
        />
      )}

      <nav className="admin__tabs" aria-label="Desks">
        {DESKS.map((item) => {
          const count = (list?.accounts ?? []).filter(
            (account) => item.id === "all" || account.role === item.id,
          ).length;
          return (
            <button
              key={item.id}
              type="button"
              className={`tab ${desk === item.id ? "tab--on" : ""}`}
              onClick={() => setDesk(item.id)}
            >
              {item.label}
              <span className="tab__count">{count}</span>
            </button>
          );
        })}
      </nav>

      {list && shown.length === 0 && <p className="admin__empty">Nobody at this desk yet.</p>}

      <ul className="people__list">
        {shown.map((account) => (
          <li
            key={account.login_id}
            className={`person ${account.is_active ? "" : "person--off"}`}
          >
            <div className="person__head">
              <div>
                <h3 className="person__name">
                  {account.display_name || `Registration number ${account.login_id}`}
                </h3>
                <p className="person__meta">
                  <span className="person__login">{account.login_id}</span>
                  <span>
                    {account.role === "committee" ? account.designation : account.role_label}
                  </span>
                  {account.category_label && <span>{account.category_label}</span>}
                  {account.department && <span>{account.department}</span>}
                </p>
              </div>
              <div className="person__tags">
                {account.is_demo && <span className="pill pill--warn">Demo account</span>}
                {!account.password_set && (
                  <span className="pill">Setup code not used yet</span>
                )}
                {!account.is_active && <span className="pill pill--retired">Disabled</span>}
                {account.locked && <span className="pill pill--warn">Locked</span>}
              </div>
            </div>
            <div className="person__actions">
              <button
                type="button"
                className="btn btn--ghost btn--small"
                onClick={() => {
                  setEditing(account);
                  setAdding(false);
                }}
              >
                Edit
              </button>
              <button
                type="button"
                className="btn btn--ghost btn--small"
                onClick={() => setPending({ account, kind: "code" })}
              >
                Reset password
              </button>
              {account.subject_id !== subjectId &&
                (account.is_active ? (
                  <button
                    type="button"
                    className="btn btn--danger btn--small"
                    onClick={() => setPending({ account, kind: "disable" })}
                  >
                    Disable
                  </button>
                ) : (
                  <button
                    type="button"
                    className="btn btn--ghost btn--small"
                    onClick={() => setPending({ account, kind: "enable" })}
                  >
                    Enable
                  </button>
                ))}
            </div>
          </li>
        ))}
      </ul>

      {pending && (
        <ConfirmSheet
          pending={pending}
          onCancel={() => setPending(null)}
          onConfirm={confirmPending}
        />
      )}

      {issued && <CodeSheet issued={issued} onDone={() => setIssued(null)} />}
    </section>
  );
}

function AccountForm({
  editing,
  designations,
  categories,
  onCancel,
  onSave,
}: {
  editing: Account | null;
  designations: string[];
  categories: { value: string; label: string }[];
  onCancel: () => void;
  onSave: (body: AccountInput) => void;
}) {
  const [form, setForm] = useState<AccountInput>(() =>
    editing
      ? {
          role: editing.role,
          login_id: editing.login_id,
          display_name: editing.display_name,
          designation: editing.designation,
          department: editing.department,
          category: editing.category,
        }
      : {
          role: "committee",
          login_id: "",
          display_name: "",
          designation: designations[0] ?? "",
          department: "",
          category: null,
        },
  );

  function set<K extends keyof AccountInput>(key: K, value: AccountInput[K]): void {
    setForm((current) => ({ ...current, [key]: value }));
  }

  const isNew = editing === null;

  return (
    <form
      className="form"
      onSubmit={(event) => {
        event.preventDefault();
        onSave({
          ...form,
          designation: form.role === "committee" ? form.designation : "",
          category: form.role === "incharge" ? form.category || categories[0]?.value : null,
        });
      }}
    >
      <h2 className="form__title">{isNew ? "Add a person" : `Edit ${editing.display_name}`}</h2>

      <div className="form__grid">
        <label className="field">
          <span className="field__label">Desk</span>
          <select
            className="field__input"
            value={form.role}
            disabled={!isNew}
            onChange={(event) => set("role", event.target.value as Role)}
          >
            {ROLE_CHOICES.map((item) => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
          {!isNew && (
            <span className="field__hint">
              A desk cannot change. Someone moving desk gets a new account.
            </span>
          )}
        </label>

        <label className="field">
          <span className="field__label">Registration number</span>
          <input
            className="field__input"
            value={form.login_id}
            disabled={!isNew}
            required
            autoCapitalize="none"
            spellCheck={false}
            onChange={(event) => set("login_id", event.target.value)}
            placeholder={form.role === "student" ? "e.g. 12416912" : "e.g. 30648"}
          />
        </label>
      </div>

      <label className="field">
        <span className="field__label">Name</span>
        <input
          className="field__input"
          value={form.display_name}
          maxLength={80}
          required
          onChange={(event) => set("display_name", event.target.value)}
          placeholder={form.role === "student" ? "As on the University record" : "e.g. Dr. A. Sharma"}
        />
      </label>

      <div className="form__grid">
        {form.role === "committee" && (
          <label className="field">
            <span className="field__label">Designation</span>
            <select
              className="field__input"
              value={form.designation}
              onChange={(event) => set("designation", event.target.value)}
            >
              {designations.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
            <span className="field__hint">
              The Category Incharge sees this beside every nomination this person passes.
            </span>
          </label>
        )}

        {form.role === "incharge" && (
          <label className="field">
            <span className="field__label">Category held</span>
            <select
              className="field__input"
              value={form.category ?? categories[0]?.value ?? ""}
              disabled={!isNew}
              onChange={(event) => set("category", event.target.value)}
            >
              {categories.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
            <span className="field__hint">One Incharge per category.</span>
          </label>
        )}

        <label className="field">
          <span className="field__label">
            {form.role === "student" ? "Programme" : "Department or school"}
          </span>
          <input
            className="field__input"
            value={form.department ?? ""}
            maxLength={120}
            onChange={(event) => set("department", event.target.value)}
            placeholder={
              form.role === "student"
                ? "e.g. B.Tech CSE (AI & ML)"
                : "e.g. School of Computer Science and Engineering"
            }
          />
        </label>
      </div>

      <div className="form__actions">
        <button type="button" className="btn btn--ghost" onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className="btn btn--primary">
          {isNew ? "Add and show setup code" : "Save"}
        </button>
      </div>
    </form>
  );
}

function ConfirmSheet({
  pending,
  onCancel,
  onConfirm,
}: {
  pending: Pending;
  onCancel: () => void;
  onConfirm: () => Promise<void>;
}) {
  const [sending, setSending] = useState(false);
  const { account, kind } = pending;
  const who = account.display_name || account.login_id;
  const title =
    kind === "code"
      ? `Reset the password for ${who}?`
      : kind === "disable"
        ? `Disable ${who}?`
        : `Enable ${who}?`;
  const body =
    kind === "code"
      ? "Their password stops working at once and they are signed out everywhere. You get a one-time setup code to give them; they use it to choose a new password."
      : kind === "disable"
        ? "They are signed out at once and cannot sign in until the account is enabled. Nothing they decided is changed."
        : "They can sign in again with their password.";

  return (
    <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="people-confirm-title">
      <div className="sheet__card">
        <h2 className="sheet__title" id="people-confirm-title">
          {title}
        </h2>
        <p className="sheet__body">{body}</p>
        <div className="form__actions">
          <button type="button" className="btn btn--ghost" onClick={onCancel} disabled={sending}>
            Cancel
          </button>
          <button
            type="button"
            className={`btn ${kind === "disable" ? "btn--danger" : "btn--primary"}`}
            disabled={sending}
            onClick={() => {
              setSending(true);
              void onConfirm().finally(() => setSending(false));
            }}
          >
            {kind === "code" ? "Reset and show code" : kind === "disable" ? "Disable" : "Enable"}
          </button>
        </div>
      </div>
    </div>
  );
}

function CodeSheet({ issued, onDone }: { issued: IssuedCode; onDone: () => void }) {
  const [copied, setCopied] = useState(false);

  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(issued.setup_code);
      setCopied(true);
    } catch {
      /* A browser that refuses the clipboard still shows the code to copy by hand. */
      setCopied(false);
    }
  }

  return (
    <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="people-code-title">
      <div className="sheet__card">
        <h2 className="sheet__title" id="people-code-title">
          Setup code for {issued.account.display_name || issued.account.login_id}
        </h2>
        <p className="sheet__body">
          Login ID <b className="person__login">{issued.account.login_id}</b>, on the{" "}
          <b>{SIGN_IN_TABS[issued.account.role]}</b> tab of the sign-in page.
        </p>
        <p className="code-reveal">{issued.setup_code}</p>
        <p className="sheet__body">{issued.note}</p>
        <div className="form__actions">
          <button type="button" className="btn btn--ghost" onClick={() => void copy()}>
            {copied ? "Copied" : "Copy code"}
          </button>
          <button type="button" className="btn btn--primary" onClick={onDone}>
            Done — I have given it to them
          </button>
        </div>
      </div>
    </div>
  );
}
