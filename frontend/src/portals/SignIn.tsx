/* Signing in, creating an account, and choosing a password with a setup code.
 *
 * Every desk has its own tab: a student, a Head of Department, a Category
 * Incharge, the Head of School and the Internal Team each sign in on theirs. The
 * tabs are drawn the way the University's own UMS sidebar draws its items - an
 * icon over a short name - so the page reads as part of UMS. The server refuses a
 * right password on the wrong tab and names the account's own; this page then
 * switches to it, keeping what was typed.
 *
 * Three things can happen here:
 *   - signing in with a login ID and password;
 *   - a student creating their own account from a registration number;
 *   - anybody using a one-time setup code from the Internal Team to choose a
 *     password - how a staff account is first opened, and how a forgotten password
 *     is replaced.
 *
 * A new password is checked against the server's rules before it is sent, so a
 * mistake shows at once; the server stays the judge, and also refuses the most
 * common passwords. A setup code must have its fixed shape before it leaves the
 * browser, so a password typed into the code box is never sent.
 *
 * The page fits one screen on a phone and on a laptop: it is the first thing a
 * student sees, and a sign-in that scrolls loses people.
 */

import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent, ReactNode } from "react";
import crest from "../assets/lpu-crest.png";
import campusBlock from "../assets/campus/campus-block.jpg";
import campusMain from "../assets/campus/campus-main.jpg";
import campusTower from "../assets/campus/campus-tower.jpg";
import {
  ApiError,
  activateAccount,
  logIn,
  normaliseAccessCode,
  registerStudent,
  wrongDesk,
} from "../api/client";
import type { Role, SessionResponse } from "../api/types";
import { ThemeToggle } from "../components/ThemeToggle";
import "./SignIn.css";

type Mode = "signin" | "create" | "code";
type FieldName = "full_name" | "login_id" | "password" | "confirm" | "setup_code";
type FieldErrors = Partial<Record<FieldName, string>>;

interface Message {
  tone: "info" | "error";
  text: string;
  /* An offer attached to the message, such as signing in instead. */
  action?: { label: string; run: () => void };
}

interface Desk {
  role: Role;
  /* The tab's name, and a shorter one for a narrow phone. */
  label: string;
  short: string;
  /* The desk's full name and what it is for, under the tabs. Spelling the name
     out there is what lets the tabs say "HoD" and "HoS". */
  title: string;
  purpose: string;
  idLabel: string;
  idPlaceholder: string;
  icon: ReactNode;
}

/* Teachers and Heads sign in with their own University registration number,
   shorter than a student's. */
const STAFF_ID_PLACEHOLDER = "e.g. 30648";

/* The campus at dusk, shown one after another behind the University's words.
   Resized copies of the photographs the author added on 7 October 2026. */
const CAMPUS = [campusMain, campusTower, campusBlock] as const;
/* Where the identity is a pane beside the form (SignIn.css). Narrower, it is a bar
   and each picture falls back to NOTHING - a phone downloads no photograph. */
const LAPTOP = "(min-width: 960px)";
const NOTHING = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";

/* Line icons on a 24-unit grid, drawn in the tab's own colour. */
function Icon({ children }: { children: ReactNode }) {
  return (
    <svg
      className="auth__desk-icon"
      viewBox="0 0 24 24"
      width="20"
      height="20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

const DESKS: readonly Desk[] = [
  {
    role: "student",
    label: "Student",
    short: "Student",
    title: "Student",
    purpose: "Turn your certificates into a nomination and follow it through review.",
    idLabel: "Registration number",
    idPlaceholder: "e.g. 12416912",
    icon: (
      <Icon>
        <path d="M22 10 12 5 2 10l10 5 10-5Z" />
        <path d="M6 12v5c3.3 2.7 8.7 2.7 12 0v-5" />
      </Icon>
    ),
  },
  {
    role: "committee",
    label: "HoD",
    short: "HoD",
    title: "Head of Department",
    purpose: "Review the nominations routed to you. Standing Committee members sign in here too.",
    idLabel: "Registration number",
    idPlaceholder: STAFF_ID_PLACEHOLDER,
    icon: (
      <Icon>
        <rect x="8" y="2.5" width="8" height="4" rx="1" />
        <path d="M16 4.5h2a2 2 0 0 1 2 2V20a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6.5a2 2 0 0 1 2-2h2" />
        <path d="m9 14 2 2 4-4" />
      </Icon>
    ),
  },
  {
    role: "incharge",
    label: "Incharge",
    short: "Incharge",
    title: "Category Incharge",
    purpose: "Work through the nominations in the category you hold.",
    idLabel: "Registration number",
    idPlaceholder: STAFF_ID_PLACEHOLDER,
    icon: (
      <Icon>
        <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
        <path d="M8 13h8" />
      </Icon>
    ),
  },
  {
    role: "hos",
    label: "HoS",
    short: "HoS",
    title: "Head of School",
    purpose: "Analytics, reports and the assistant across every department.",
    idLabel: "Registration number",
    idPlaceholder: STAFF_ID_PLACEHOLDER,
    icon: (
      <Icon>
        <path d="M3 21h18" />
        <path d="M12 3 4 8h16Z" />
        <path d="M6 11v7M10 11v7M14 11v7M18 11v7" />
      </Icon>
    ),
  },
  {
    role: "cos",
    label: "CoS",
    short: "CoS",
    title: "Coordinator of School",
    purpose: "Analytics, reports and the assistant across every department.",
    idLabel: "Registration number",
    idPlaceholder: STAFF_ID_PLACEHOLDER,
    icon: (
      <Icon>
        <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
      </Icon>
    ),
  },
  {
    role: "admin",
    label: "Internal Team",
    short: "Team",
    title: "Internal Team",
    purpose: "Accounts, the benefit catalogue and the portal's settings.",
    idLabel: "Registration number",
    idPlaceholder: STAFF_ID_PLACEHOLDER,
    icon: (
      <Icon>
        <circle cx="9" cy="8" r="3.5" />
        <path d="M2.5 20a6.5 6.5 0 0 1 13 0" />
        <path d="M16 4.6a3.5 3.5 0 0 1 0 6.8" />
        <path d="M18.5 14.2A6.5 6.5 0 0 1 21.5 20" />
      </Icon>
    ),
  },
];

/* A link can open one desk directly: .../#hod, #incharge, #hos, #team, #student. */
const DESK_LINKS: Record<string, Role> = {
  student: "student",
  hod: "committee",
  committee: "committee",
  incharge: "incharge",
  hos: "hos",
  cos: "cos",
  team: "admin",
  admin: "admin",
};

const DESK_KEY = "edurev.desk";
const PASSWORD_MIN = 8;
const PASSWORD_MAX = 128;
/* A student's registration number has 8 digits; staff numbers are shorter and
   come to this portal through the Internal Team. */
const REGISTRATION_NUMBER = /^[0-9]{8}$/;

function deskOf(role: Role): Desk {
  return DESKS.find((desk) => desk.role === role) ?? DESKS[0];
}

/* The desk a link asked for, else the one this browser last signed in at, else
   Student. The remembered desk is a convenience and may be unavailable. */
function initialDesk(): Role {
  const linked = DESK_LINKS[window.location.hash.replace(/^#/, "").toLowerCase()];
  if (linked) return linked;
  try {
    const remembered = window.localStorage.getItem(DESK_KEY);
    if (remembered && DESKS.some((desk) => desk.role === remembered)) return remembered as Role;
  } catch {
    /* Site data blocked: start on Student. */
  }
  return "student";
}

function rememberDesk(role: Role): void {
  try {
    window.localStorage.setItem(DESK_KEY, role);
  } catch {
    /* Not remembered next time; nothing else depends on it. */
  }
}

/* The server's rules that can be checked here. The list of common passwords is
   the server's alone. */
function passwordProblem(password: string, loginId: string): string | null {
  const normalised = password.normalize("NFKC");
  const length = [...normalised].length;
  if (normalised.trim().length === 0 || length < PASSWORD_MIN) {
    return `Use at least ${PASSWORD_MIN} characters. A short phrase is easy to remember.`;
  }
  if (length > PASSWORD_MAX) return `Use at most ${PASSWORD_MAX} characters.`;
  const typedId = loginId.trim().toLowerCase();
  if (typedId.length >= 4 && normalised.toLowerCase().includes(typedId)) {
    return "Leave your registration number out of the password.";
  }
  return null;
}

/* A refusal from the server naming the field it is about, or null. */
function fieldRefusal(error: unknown): { field: FieldName; message: string } | null {
  if (!(error instanceof ApiError) || error.status !== 422) return null;
  const detail = error.detail as { field?: unknown; message?: unknown } | null;
  if (!detail || typeof detail.field !== "string" || typeof detail.message !== "string") return null;
  const known: FieldName[] = ["full_name", "login_id", "password", "confirm", "setup_code"];
  const field = known.find((name) => name === detail.field);
  return field ? { field, message: detail.message } : null;
}

export function SignIn({
  onSignedIn,
  notice = null,
}: {
  onSignedIn: (session: SessionResponse) => void;
  /* Why the last session ended, when the server said: signed in elsewhere, or
     expired. Shown above the form until the next attempt. Read once: the page
     is mounted afresh every time a session ends. */
  notice?: string | null;
}) {
  const [role, setRole] = useState<Role>(initialDesk);
  const [mode, setMode] = useState<Mode>("signin");
  /* Whether the setup-code form is replacing a forgotten password or opening a
     new account. Same request either way; different words. */
  const [resetting, setResetting] = useState(false);
  const [loginId, setLoginId] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [code, setCode] = useState("");
  const [reveal, setReveal] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [message, setMessage] = useState<Message | null>(
    notice ? { tone: "info", text: notice } : null,
  );
  const [errors, setErrors] = useState<FieldErrors>({});
  const [pending, setPending] = useState(false);

  const firstField = useRef<HTMLInputElement>(null);
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const ids = useId();
  const desk = deskOf(role);
  const isStudent = role === "student";
  const choosing = mode !== "signin";

  /* A new form gets the cursor in its first box. Not on the first paint: a phone
     would open its keyboard over the page before anybody chose a desk. Keyed on
     the form shown rather than on a first-run flag, which a development build's
     double-run effects would spend. */
  const shownForm = useRef(`${mode}:${resetting}`);
  useEffect(() => {
    const now = `${mode}:${resetting}`;
    if (now === shownForm.current) return;
    shownForm.current = now;
    firstField.current?.focus();
  }, [mode, resetting]);

  function clearFeedback(): void {
    setErrors({});
    setMessage(null);
  }

  function chooseDesk(next: Role): void {
    if (next === role) return;
    setRole(next);
    setLoginId("");
    setPassword("");
    setConfirm("");
    setCode("");
    clearFeedback();
    /* Creating an account is a student's; staff open theirs with a setup code. */
    if (mode === "create" && next !== "student") {
      setMode("code");
      setResetting(false);
    }
  }

  function openMode(next: Mode, reset = false): void {
    setMode(next);
    setResetting(reset);
    setPassword("");
    setConfirm("");
    setCode("");
    clearFeedback();
  }

  function onTabKey(event: KeyboardEvent<HTMLButtonElement>, index: number): void {
    const last = DESKS.length - 1;
    const target =
      event.key === "ArrowRight"
        ? (index + 1) % DESKS.length
        : event.key === "ArrowLeft"
          ? (index - 1 + DESKS.length) % DESKS.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? last
              : null;
    if (target === null) return;
    event.preventDefault();
    chooseDesk(DESKS[target].role);
    tabRefs.current[target]?.focus();
  }

  function watchCaps(event: KeyboardEvent<HTMLInputElement>): void {
    setCapsLock(event.getModifierState("CapsLock"));
  }

  /* What the browser can check before anything is sent. */
  function problems(): FieldErrors {
    const found: FieldErrors = {};
    const typed = loginId.trim();
    if (mode === "create" && fullName.trim().split(/\s+/).filter(Boolean).length < 2) {
      found.full_name =
        "Give your full name as on your Aadhaar card or University ID - first name and surname.";
    }
    if (!typed) {
      found.login_id = `Enter your ${desk.idLabel.toLowerCase()}.`;
    } else if (mode === "create" && !REGISTRATION_NUMBER.test(typed)) {
      found.login_id =
        "A student registration number has 8 digits, like 12416912. Staff accounts are added by the Internal Team.";
    }
    if (mode === "signin") {
      if (!password) found.password = "Enter your password.";
      return found;
    }
    if (mode === "code" && normaliseAccessCode(code) === null) {
      found.setup_code = "A setup code looks like EDU-4K7P-Q9XM.";
    }
    const weak = passwordProblem(password, typed);
    if (weak) found.password = weak;
    else if (password !== confirm) found.confirm = "The two passwords are not the same.";
    return found;
  }

  async function submit(event: FormEvent): Promise<void> {
    event.preventDefault();
    if (pending) return;
    const found = problems();
    setErrors(found);
    setMessage(null);
    if (Object.keys(found).length > 0) return;
    setPending(true);
    try {
      let session: SessionResponse;
      if (mode === "signin") {
        session = await logIn(role, loginId, password);
      } else if (mode === "create") {
        session = await registerStudent(loginId, password, fullName);
      } else {
        session = await activateAccount(role, loginId, normaliseAccessCode(code) ?? "", password);
      }
      rememberDesk(session.role);
      onSignedIn(session);
    } catch (cause) {
      handleRefusal(cause);
    } finally {
      setPending(false);
    }
  }

  function handleRefusal(cause: unknown): void {
    const elsewhere = wrongDesk(cause);
    if (elsewhere) {
      /* The secret was right, so everything typed is kept: one more press opens
         the account on its own tab. */
      const own = deskOf(elsewhere.desk);
      setRole(own.role);
      setErrors({});
      setMessage({
        tone: "info",
        text: `That is a ${own.title} account, so the ${own.title} tab is open now. Press "${submitLabel()}" again.`,
      });
      return;
    }
    const refusal = fieldRefusal(cause);
    if (refusal) {
      setErrors({ [refusal.field]: refusal.message });
      return;
    }
    if (cause instanceof ApiError && cause.status === 409 && mode === "create") {
      setMessage({
        tone: "error",
        text: cause.message,
        action: { label: "Sign in instead", run: () => openMode("signin") },
      });
      return;
    }
    setMessage({
      tone: "error",
      text: cause instanceof ApiError ? cause.message : "Could not reach the portal. Try again.",
    });
  }

  function heading(): string {
    if (mode === "create") return "Create your account";
    if (mode === "code") return resetting ? "Reset your password" : "Set up your account";
    return "Sign in";
  }

  /* One line under the heading: what this form needs from the person. */
  function subheading(): string {
    if (mode === "create") return "For students. Staff accounts are made by the Internal Team.";
    if (mode === "code") {
      return resetting
        ? "A new setup code from the Internal Team replaces your password."
        : "Use the setup code the Internal Team gave you.";
    }
    return "Choose your desk, then enter your details.";
  }

  function submitLabel(): string {
    if (mode === "create") return "Create account";
    if (mode === "code") return resetting ? "Set new password" : "Set password and sign in";
    return "Sign in";
  }

  function busyLabel(): string {
    if (mode === "create") return "Creating your account…";
    if (mode === "code") return "Saving your password…";
    return "Signing in…";
  }

  const tabId = (role: Role) => `${ids}-tab-${role}`;
  const panelId = `${ids}-panel`;
  /* The length rule sits in the empty box itself, so it costs no line of its
     own; Caps Lock, when on, is worth one. */
  const passwordNote = capsLock ? "Caps Lock is on." : undefined;

  const passwordInput = (
    <Field
      id={`${ids}-password`}
      label={choosing ? "New password" : "Password"}
      error={errors.password}
      hint={passwordNote}
      aside={
        mode === "signin" ? (
          <button type="button" className="auth__link" onClick={() => openMode("code", true)}>
            Forgot password?
          </button>
        ) : undefined
      }
    >
      {(described) => (
        <div className="auth__secret">
          <input
            id={`${ids}-password`}
            className="auth__input auth__input--secret"
            type={reveal ? "text" : "password"}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            onKeyDown={watchCaps}
            onKeyUp={watchCaps}
            autoComplete={choosing ? "new-password" : "current-password"}
            autoCapitalize="none"
            spellCheck={false}
            placeholder={choosing ? `${PASSWORD_MIN}+ characters` : undefined}
            aria-invalid={Boolean(errors.password)}
            aria-describedby={described}
            maxLength={PASSWORD_MAX * 2}
          />
          <button
            type="button"
            className="auth__reveal"
            aria-pressed={reveal}
            aria-label={reveal ? "Hide password" : "Show password"}
            onClick={() => setReveal((shown) => !shown)}
          >
            {reveal ? "Hide" : "Show"}
          </button>
        </div>
      )}
    </Field>
  );

  return (
    <div className="auth">
      <aside className="auth__identity">
        {/* The campus itself behind the University's words, one photograph after
            another; on a phone the identity is a bar and none is loaded. */}
        <div className="auth__photos" aria-hidden="true">
          {CAMPUS.map((photo) => (
            <picture key={photo}>
              <source media={LAPTOP} srcSet={photo} />
              <img src={NOTHING} alt="" decoding="async" />
            </picture>
          ))}
        </div>
        <div className="auth__institution">
          <img className="auth__crest" src={crest} alt="" width={48} height={48} />
          <p className="auth__university">
            <b>Lovely Professional University</b>
            <span>Division of Academic Affairs</span>
          </p>
        </div>

        <div className="auth__statement">
          <h1 className="auth__wordmark">EDU Revolution</h1>
          <p className="auth__purpose">
            Your certificates, internships and projects, counted toward your degree.
          </p>
        </div>

        <div className="auth__closing">
          <ol className="auth__steps">
            <li>
              <b>Upload what you achieved</b>
              <span>Certificates, offer letters, project reports.</span>
            </li>
            <li>
              <b>Get your nomination ready</b>
              <span>The portal reads your documents and prepares it with you.</span>
            </li>
            <li>
              <b>Your school reviews it</b>
              <span>People decide. The portal never approves anything on its own.</span>
            </li>
          </ol>
          <p className="auth__motto">Transforming Education, Transforming India</p>
        </div>
      </aside>

      <main className="auth__main">
        <ThemeToggle className="auth__theme" />
        <div className="auth__card">
          <header className="auth__head">
            <h2 className="auth__title">{heading()}</h2>
            <p className="auth__subtitle">{subheading()}</p>
          </header>

          <div className="auth__desks" role="tablist" aria-label="Desk">
            {DESKS.map((item, index) => (
              <button
                key={item.role}
                ref={(element) => {
                  tabRefs.current[index] = element;
                }}
                id={tabId(item.role)}
                type="button"
                role="tab"
                aria-selected={item.role === role}
                aria-controls={panelId}
                tabIndex={item.role === role ? 0 : -1}
                className="auth__desk"
                onClick={() => chooseDesk(item.role)}
                onKeyDown={(event) => onTabKey(event, index)}
                aria-label={item.title}
                title={item.title}
              >
                {item.icon}
                <span className="auth__desk-long" aria-hidden="true">
                  {item.label}
                </span>
                <span className="auth__desk-short" aria-hidden="true">
                  {item.short}
                </span>
              </button>
            ))}
          </div>

          {!choosing && (
            <p className="auth__caption">
              <b>{desk.title}.</b> {desk.purpose}
            </p>
          )}

          <form
            id={panelId}
            role="tabpanel"
            aria-labelledby={tabId(role)}
            className={`auth__form ${choosing ? "auth__form--choosing" : ""}`}
            onSubmit={submit}
            noValidate
          >
            {message && (
              <div
                className={`auth__message auth__message--${message.tone}`}
                role={message.tone === "error" ? "alert" : "status"}
              >
                <span>{message.text}</span>
                {message.action && (
                  <button type="button" className="auth__link" onClick={message.action.run}>
                    {message.action.label}
                  </button>
                )}
              </div>
            )}

            {mode === "create" && (
              <Field
                id={`${ids}-name`}
                label="Full name, as on your Aadhaar or University ID"
                error={errors.full_name}
              >
                {(described) => (
                  <input
                    ref={firstField}
                    id={`${ids}-name`}
                    className="auth__input"
                    value={fullName}
                    onChange={(event) => setFullName(event.target.value)}
                    autoComplete="name"
                    autoCapitalize="words"
                    placeholder="First name and surname"
                    aria-invalid={Boolean(errors.full_name)}
                    aria-describedby={described}
                    maxLength={80}
                  />
                )}
              </Field>
            )}

            <div className={mode === "code" ? "auth__pair" : undefined}>
              <Field id={`${ids}-login`} label={desk.idLabel} error={errors.login_id}>
                {(described) => (
                  <input
                    ref={mode === "create" ? undefined : firstField}
                    id={`${ids}-login`}
                    className="auth__input"
                    value={loginId}
                    onChange={(event) => setLoginId(event.target.value)}
                    autoComplete="username"
                    autoCapitalize="none"
                    spellCheck={false}
                    /* A student's number is only ever digits. A staff account made
                       for testing may hold letters, so staff keep the full keyboard. */
                    inputMode={isStudent ? "numeric" : "text"}
                    placeholder={desk.idPlaceholder}
                    aria-invalid={Boolean(errors.login_id)}
                    aria-describedby={described}
                    maxLength={64}
                  />
                )}
              </Field>

              {mode === "code" && (
                <Field id={`${ids}-code`} label="Setup code" error={errors.setup_code}>
                  {(described) => (
                    <input
                      id={`${ids}-code`}
                      className="auth__input auth__input--code"
                      value={code}
                      onChange={(event) => setCode(event.target.value.toUpperCase())}
                      autoComplete="one-time-code"
                      autoCapitalize="characters"
                      spellCheck={false}
                      placeholder="EDU-XXXX-XXXX"
                      aria-invalid={Boolean(errors.setup_code)}
                      aria-describedby={described}
                      maxLength={20}
                    />
                  )}
                </Field>
              )}
            </div>

            {choosing ? (
              <div className="auth__pair">
                {passwordInput}
                <Field id={`${ids}-confirm`} label="Type it again" error={errors.confirm}>
                  {(described) => (
                    <input
                      id={`${ids}-confirm`}
                      className="auth__input"
                      type={reveal ? "text" : "password"}
                      value={confirm}
                      onChange={(event) => setConfirm(event.target.value)}
                      onKeyDown={watchCaps}
                      onKeyUp={watchCaps}
                      autoComplete="new-password"
                      autoCapitalize="none"
                      spellCheck={false}
                      aria-invalid={Boolean(errors.confirm)}
                      aria-describedby={described}
                      maxLength={PASSWORD_MAX * 2}
                    />
                  )}
                </Field>
              </div>
            ) : (
              passwordInput
            )}

            <button type="submit" className="auth__submit" disabled={pending} aria-busy={pending}>
              {pending ? busyLabel() : submitLabel()}
            </button>
          </form>

          <p className="auth__switch">
            {mode === "signin" && isStudent && (
              <>
                New here?{" "}
                <button type="button" className="auth__link" onClick={() => openMode("create")}>
                  Create an account
                </button>
              </>
            )}
            {mode === "signin" && !isStudent && (
              <>
                First time here?{" "}
                <button type="button" className="auth__link" onClick={() => openMode("code")}>
                  Set up your account
                </button>
              </>
            )}
            {mode !== "signin" && (
              <button type="button" className="auth__link" onClick={() => openMode("signin")}>
                Back to sign in
              </button>
            )}
          </p>
        </div>

        <p className="auth__assurance">
          Nobody can read your password back, the Internal Team included.
        </p>
      </main>
    </div>
  );
}

/* One labelled box, its hint or error underneath, and an optional control beside
   the label. The input itself is passed as a function of the ids that describe it. */
function Field({
  id,
  label,
  error,
  hint,
  aside,
  children,
}: {
  id: string;
  label: string;
  error?: string;
  hint?: string;
  aside?: ReactNode;
  children: (describedBy: string | undefined) => ReactNode;
}) {
  const note = error ?? hint;
  const noteId = note ? `${id}-note` : undefined;
  return (
    <div className="auth__field">
      <div className="auth__label-row">
        <label className="auth__label" htmlFor={id}>
          {label}
        </label>
        {aside}
      </div>
      {children(noteId)}
      {note && (
        <p id={noteId} className={error ? "auth__note auth__note--error" : "auth__note"}>
          {note}
        </p>
      )}
    </div>
  );
}
