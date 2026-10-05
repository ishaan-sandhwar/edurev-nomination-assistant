/* The one thing a student account without a name can do: give it.
 *
 * Accounts made before the portal asked for a full name (5 October 2026) open on
 * this box and nothing else. The name is checked on the server as at registration -
 * first name and surname, letters, not a placeholder - and then it is the name on
 * the student's nominations, compared by reviewers with the name printed on every
 * certificate they upload.
 */

import { useState, type FormEvent } from "react";
import { ApiError, nameOwnAccount } from "../api/client";
import type { SessionResponse } from "../api/types";

export function NameGate({ onNamed }: { onNamed: (session: SessionResponse) => void }) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function submit(event: FormEvent): Promise<void> {
    event.preventDefault();
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      onNamed(await nameOwnAccount(name));
    } catch (cause) {
      const detail = cause instanceof ApiError ? (cause.detail as { message?: string } | null) : null;
      setError(detail?.message ?? (cause instanceof ApiError ? cause.message : "That could not be saved."));
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="panel name-gate" aria-labelledby="name-gate-title">
      <h2 className="panel__title" id="name-gate-title">
        Your full name first
      </h2>
      <p className="name-gate__why">
        Give your name as it is on your Aadhaar card or University ID. Reviewers compare
        it with every document you upload, so it must be your real name.
      </p>
      <form className="name-gate__form" onSubmit={submit} noValidate>
        <label className="field">
          <span className="field__label">Full name</span>
          <input
            className="field__input"
            value={name}
            onChange={(event) => setName(event.target.value)}
            autoComplete="name"
            autoCapitalize="words"
            placeholder="First name and surname"
            maxLength={80}
            aria-invalid={Boolean(error)}
            autoFocus
          />
        </label>
        {error && <p className="notice notice--gap">{error}</p>}
        <button className="button button--primary" type="submit" disabled={pending || !name.trim()}>
          {pending ? "Saving…" : "Save and continue"}
        </button>
      </form>
    </section>
  );
}
