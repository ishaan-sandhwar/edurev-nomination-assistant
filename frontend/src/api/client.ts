/* Talking to the FastAPI layer.
 *
 * Requests are debounced and superseded rather than queued: while someone is
 * typing a CGPA, only the last value matters, and an in-flight request for an
 * older value is aborted. That is what keeps the ledger from flickering through
 * stale results — the "lag" in a form-driven interface is almost always a
 * response arriving after the one that replaced it.
 *
 * The session token is held in sessionStorage, not localStorage. On a shared
 * machine — which a demo laptop and a lab desktop both are — a token that
 * outlives the tab is a session the next person inherits. It survives a reload,
 * which is all it needs to do. Every accessor is wrapped, because a browser set
 * to block site data throws on read rather than returning null.
 */

import type {
  ForwardOptions,
  Account,
  AccountAudit,
  AccountInput,
  AccountList,
  AdminCategoryList,
  IssuedCode,
  SessionAccount,
  DiscoveredRecipe,
  DiscoveryList,
  DiscoveryRunInput,
  DiscoveryRunResult,
  ClaimDraft,
  Benefit,
  BenefitHistory,
  BenefitInput,
  BenefitList,
  CategoriesResponse,
  CoursesResponse,
  DocumentRequirement,
  EvidenceList,
  ExtractionResult,
  GateReason,
  GradeUpLearnedResponse,
  GradeUpRoutesResponse,
  CheckRecord,
  Identity,
  NominationDetail,
  NominationList,
  Grant,
  NominationSummary,
  NotCheckedEntry,
  NotCheckedReasons,
  UncheckedDocument,
  OpenCategoriesResponse,
  PolishedNote,
  PrepareRequest,
  PrepareResponse,
  ProfileIn,
  ResearchAgain,
  Role,
  RoutingOverview,
  SecurityEvents,
  HodProfile,
  StatementReading,
  SessionResponse,
  WorkflowAction,
  NoteStyle,
  WrittenNote,
  WrongDeskDetail,
  AnalyticsFilters,
  AnalyticsOverview,
  AssistantAnswer,
  StudentRecord,
  StudentRow,
  Summary,
} from "./types";

/* Where the API is.
 *
 * In a built bundle, the page's own origin: scripts/serve.py serves the bundle and
 * the API from one port, http or https, so every request is same-origin and the
 * page's Content Security Policy can say connect-src 'self' and mean it.
 *
 * In development (Vite on 5173), the page's own hostname on port 8000 rather than
 * loopback. A phone opening http://192.168.1.20:5173 would send every request to
 * 127.0.0.1:8000 - which, on the phone, is the phone.
 *
 * VITE_API_BASE still overrides, for the case where the two are not co-located. */
const API_PORT = "8000";
const BASE =
  import.meta.env.VITE_API_BASE ??
  (import.meta.env.DEV
    ? `${window.location.protocol}//${window.location.hostname}:${API_PORT}`
    : "");
const TOKEN_HEADER = "X-Session-Token";
const TOKEN_KEY = "edurev.session";

export class ApiError extends Error {
  status: number;
  /* The server's `detail` when it is an object rather than a sentence. A refusal
     the interface has to act on — not merely print — carries its particulars
     here: the reuse block is a 409 whose detail names the documents involved and
     what it wants back. Flattening that to a string threw the particulars away
     and left a student reading raw JSON. */
  detail: unknown;

  constructor(message: string, status: number, detail: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/* The shape of a refusal that is asking for something, rather than reporting a
   fault. `needs` names what the interface must collect before retrying. */
export interface NeedsDeclaration {
  message: string;
  needs: "reuse_note";
  documents: string[];
}

/* True when this refusal is the reuse block: a document in the packet already
   backs an accepted nomination, and the student is asked to say so in their own
   words before the submission goes on.
 *
 * It stops the submission; it does not refuse it. The guide does not say whether
 * one achievement may back two benefits (docs/data_gaps.md §7), so the system
 * reports the prior use and leaves the ruling to the Committee. */
export function needsReuseNote(error: unknown): NeedsDeclaration | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as Partial<NeedsDeclaration> | null;
  if (!detail || detail.needs !== "reuse_note") return null;
  return {
    message: detail.message ?? "",
    needs: "reuse_note",
    documents: Array.isArray(detail.documents) ? detail.documents : [],
  };
}

/* A send stopped because a document the issuer's site could check is neither
   checked nor explained. Picking a reason is always enough to send. */
export interface NeedsVerification {
  message: string;
  documents: UncheckedDocument[];
  reasons: NotCheckedReasons;
}

export function needsVerification(error: unknown): NeedsVerification | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as (Partial<NotCheckedReasons> & {
    message?: string;
    needs?: string;
    documents?: unknown;
  }) | null;
  if (!detail || detail.needs !== "verification" || !Array.isArray(detail.documents)) return null;
  return {
    message: detail.message ?? "",
    documents: detail.documents as UncheckedDocument[],
    reasons: {
      reasons: Array.isArray(detail.reasons) ? detail.reasons : [],
      other: detail.other ?? "other",
      min_other_chars: detail.min_other_chars ?? 10,
      max_detail_chars: detail.max_detail_chars ?? 300,
    },
  };
}

/* One reason as the save and the send carry it. */
export type NotCheckedIn = NotCheckedEntry & { document_id: string };

export function notCheckedList(given: Record<string, NotCheckedEntry>): NotCheckedIn[] {
  return Object.entries(given).map(([document_id, entry]) => ({ document_id, ...entry }));
}

/* The reasons a student may give, asked once per page load. */
let offered: Promise<NotCheckedReasons> | null = null;

export function notCheckedReasons(): Promise<NotCheckedReasons> {
  offered ??= request<NotCheckedReasons>("/api/verification/reasons").catch((cause) => {
    offered = null;
    throw cause;
  });
  return offered;
}

/* The Verify button for a page a saved draft already holds: every automatic check
   run again on the server's copy, with a badge or share link when one is given. The
   file is on the server, so only the link travels; the answer is the new reading. */
export function checkHeldPage(
  nominationId: string,
  documentId: string,
  link = "",
): Promise<ExtractionResult> {
  return request<ExtractionResult>(
    `/api/nominations/${nominationId}/evidence/${documentId}/check`,
    { method: "POST", body: JSON.stringify({ link }) },
  );
}

export interface CannotApply {
  message: string;
  reasons: GateReason[];
}

/* True when a send was stopped because the draft misses a published bar - a
   CGPA below the category's floor, say. The reasons are shown in place, so the
   student reads why rather than an error with no way on. */
export function cannotApply(error: unknown): CannotApply | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as {
    message?: string;
    needs?: string;
    reasons?: unknown;
    missing?: unknown;
  } | null;
  if (!detail) return null;
  if (detail.needs === "eligibility") {
    return {
      message: detail.message ?? "",
      reasons: Array.isArray(detail.reasons) ? (detail.reasons as GateReason[]) : [],
    };
  }
  /* The nomination is not filled in yet - no name, no registration number, or no
     page a person can read. Shown in the same place, worded as what to add. */
  if (detail.needs === "completeness" && Array.isArray(detail.missing)) {
    return {
      message: detail.message ?? "",
      reasons: (detail.missing as { field: string; label: string }[]).map((item) => ({
        code: item.field,
        text: item.label,
        short: item.label,
        where: item.field === "documents" ? "claim" : "profile",
        missing: true,
      })),
    };
  }
  return null;
}

/* ------------------------------------------------------------------ session */

export function readToken(): string | null {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

function writeToken(token: string | null): void {
  try {
    if (token === null) window.sessionStorage.removeItem(TOKEN_KEY);
    else window.sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* A browser blocking site data still works; the session just ends on reload. */
  }
}

function authHeaders(): Record<string, string> {
  const token = readToken();
  return token ? { [TOKEN_HEADER]: token } : {};
}

/* ------------------------------------------------------------------ request */

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...authHeaders(),
        ...(init?.headers ?? {}),
      },
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError(
      "The assistant is not reachable. Start it with: uvicorn src.api.main:app --reload",
      0,
    );
  }

  if (!response.ok) throw await toError(response, path);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/* Fired when the server says the session behind this tab's token is over - it
   expired, went idle, the Internal Team signed the account out, or the same
   account signed in somewhere else. The app listens and returns to the sign-in
   screen instead of leaving every panel showing "This session is not open" beside
   data it can no longer refresh. The event's detail is the server's sentence, so
   the sign-in screen can say which of those it was. */
export const SESSION_ENDED = "edurev:session-ended";

/* FastAPI reports a refusal as {"detail": "..."}. Surfacing that sentence beats
   "Request failed": it is the one written to be read by whoever hit it. */
async function toError(response: Response, path: string): Promise<ApiError> {
  const endsSession = response.status === 401 && readToken() !== null;
  const body = await response.text();
  let message = body || `Request to ${path} failed`;
  let detail: unknown = null;
  try {
    const parsed = JSON.parse(body) as { detail?: unknown };
    if (typeof parsed.detail === "string") {
      message = parsed.detail;
    } else if (
      parsed.detail !== null &&
      typeof parsed.detail === "object" &&
      !Array.isArray(parsed.detail)
    ) {
      /* An object detail is a refusal with particulars — the reuse block is the
         one that exists today. Its `message` is the sentence to show; the rest
         is carried on the error for whoever has to act on it. */
      detail = parsed.detail;
      const spoken = (parsed.detail as { message?: unknown }).message;
      if (typeof spoken === "string") message = spoken;
    } else if (Array.isArray(parsed.detail)) {
      /* A 422 from FastAPI: detail is a list of {loc, msg}. Rendering the raw
         array shows the student a JSON dump, which is barely a message at all. */
      message = parsed.detail
        .map((item) => {
          const entry = item as { loc?: unknown[]; msg?: string };
          const field = (entry.loc ?? []).filter((part) => part !== "body").join(" → ");
          return field ? `${field}: ${entry.msg ?? "is not valid"}` : (entry.msg ?? "");
        })
        .filter(Boolean)
        .join("; ");
    }
  } catch {
    /* Not JSON. The raw body is the better message. */
  }
  if (endsSession) {
    writeToken(null);
    window.dispatchEvent(new CustomEvent<string>(SESSION_ENDED, { detail: message }));
  }
  return new ApiError(message, response.status, detail);
}

/* ---------------------------------------------------------------- read-only */

export function fetchCategories(signal?: AbortSignal): Promise<CategoriesResponse> {
  return request<CategoriesResponse>("/api/categories", { signal });
}

export function fetchCourses(signal?: AbortSignal): Promise<CoursesResponse> {
  return request<CoursesResponse>("/api/courses", { signal });
}

export function fetchGradeUpRoutes(signal?: AbortSignal): Promise<GradeUpRoutesResponse> {
  return request<GradeUpRoutesResponse>("/api/grade-upgradation/routes", { signal });
}

/* Levels the Committee accepted that the table does not print (signed-in only). */
export function fetchGradeUpLearned(signal?: AbortSignal): Promise<GradeUpLearnedResponse> {
  return request<GradeUpLearnedResponse>("/api/grade-upgradation/learned", { signal });
}

/* The finding for a file this student uploaded, worked out again - asked while a
   lookup on the server's machine is still running. 404 once the server no longer
   holds the reading (a restart); the portal then keeps the finding it has. */
/* `receipt` names a payment receipt uploaded in this session; the server reads the
   amount off that receipt itself and sets it as the certificate's fee. */
export function researchAgain(
  documentId: string,
  signal?: AbortSignal,
  receipt?: string,
): Promise<ResearchAgain> {
  const query = receipt ? `?receipt=${encodeURIComponent(receipt)}` : "";
  return request<ResearchAgain>(`/api/research/${encodeURIComponent(documentId)}${query}`, {
    signal,
  });
}

export function fetchChecklist(
  category: string,
  signal?: AbortSignal,
): Promise<{ category: string; label: string; documents: DocumentRequirement[] }> {
  return request(`/api/checklist/${category}`, { signal });
}

export function prepare(body: PrepareRequest, signal?: AbortSignal): Promise<PrepareResponse> {
  return request<PrepareResponse>("/api/prepare", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });
}

/* Which categories this standing can apply under, asked before one is chosen, so
   a category the student's CGPA closes says so on its tile. */
export function openCategories(
  standing: ProfileIn,
  signal?: AbortSignal,
): Promise<OpenCategoriesResponse> {
  return request<OpenCategoriesResponse>("/api/categories/open", {
    method: "POST",
    body: JSON.stringify(standing),
    signal,
  });
}

/* ------------------------------------------------------------------ portals */

/* The shape every setup code has. Mirrors ACCESS_CODE_SHAPE on the server; the
 * sign-in page refuses to send anything that fails it, so a password typed into
 * the code box never leaves this browser. */
const ACCESS_CODE_SHAPE = /^EDU-[A-Z0-9]{4}-[A-Z0-9]{4}$/;

/* The code as the server stores it, or null when what was typed is not a code.
 * Case, spaces and missing hyphens are forgiven, as they are on the server. */
export function normaliseAccessCode(raw: string): string | null {
  let folded = raw.replace(/\s+/g, "").toUpperCase();
  if (folded.length === 11 && folded.startsWith("EDU") && !folded.includes("-")) {
    folded = `${folded.slice(0, 3)}-${folded.slice(3, 7)}-${folded.slice(7)}`;
  }
  return ACCESS_CODE_SHAPE.test(folded) ? folded : null;
}

/* Sign in on one desk's tab with a login ID and password.
 *
 * The desk must be the account's own - the server answers 409 with the right one
 * otherwise (see `wrongDesk`). A Category Incharge's category comes from the
 * account; nothing here chooses it. Signing in ends the account's other session. */
export async function logIn(
  role: Role,
  loginId: string,
  password: string,
): Promise<SessionResponse> {
  return opened(
    request<SessionResponse>("/api/login", {
      method: "POST",
      body: JSON.stringify({ role, login_id: loginId.trim(), password }),
    }),
  );
}

/* A student creates their own account from a registration number and a password,
 * and is signed in to it. */
export async function registerStudent(
  loginId: string,
  password: string,
  fullName: string,
): Promise<SessionResponse> {
  return opened(
    request<SessionResponse>("/api/accounts/register", {
      method: "POST",
      body: JSON.stringify({ login_id: loginId.trim(), password, full_name: fullName.trim() }),
    }),
  );
}

/* Who the Head of Department holding a nomination may send it on to. */
export async function listForwardOptions(
  nominationId: string,
  signal?: AbortSignal,
): Promise<ForwardOptions> {
  return request<ForwardOptions>(`/api/nominations/${encodeURIComponent(nominationId)}/forward-options`, {
    signal,
  });
}

/* Send it on, confirmed. Moves who reads it; decides nothing. */
export async function forwardNomination(
  nominationId: string,
  to: string,
  note: string,
): Promise<{ assigned_to: string; outcome: string }> {
  return request(`/api/nominations/${encodeURIComponent(nominationId)}/forward`, {
    method: "POST",
    body: JSON.stringify({ to, note: note.trim(), confirm: true }),
  });
}

/* A student gives their full name, on an account made before it was asked for.
 * Answers with who the session belongs to now, name included. */
export async function nameOwnAccount(fullName: string): Promise<SessionResponse> {
  return request<SessionResponse>("/api/account/name", {
    method: "POST",
    body: JSON.stringify({ full_name: fullName.trim() }),
  });
}

/* Choose a password with the one-time setup code the Internal Team issued, and be
 * signed in. How a staff account is first opened, and how any forgotten password
 * is replaced. `setupCode` must already be in its canonical shape. */
export async function activateAccount(
  role: Role,
  loginId: string,
  setupCode: string,
  password: string,
): Promise<SessionResponse> {
  return opened(
    request<SessionResponse>("/api/accounts/activate", {
      method: "POST",
      body: JSON.stringify({ role, login_id: loginId.trim(), setup_code: setupCode, password }),
    }),
  );
}

/* Keep the token a sign-in returned, for every later request from this tab. */
async function opened(pending: Promise<SessionResponse>): Promise<SessionResponse> {
  const session = await pending;
  writeToken(session.token);
  return session;
}

/* The desk an account belongs to, when a sign-in was refused for being on another
 * desk's tab; null for any other refusal. */
export function wrongDesk(error: unknown): WrongDeskDetail | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as Partial<WrongDeskDetail> | null;
  if (!detail || typeof detail.desk !== "string") return null;
  return { message: detail.message ?? error.message, desk: detail.desk };
}

/* Mark one check point confirmed, or clear it.
 *
 * Returns the whole check map rather than the single row, so two reviewers with
 * the same nomination open converge on the server's answer instead of each
 * holding their own idea of what has been ticked. */
export function setCheck(
  nominationId: string,
  code: string,
  checked: boolean,
): Promise<{ checks: Record<string, CheckRecord> }> {
  return request(
    `/api/nominations/${encodeURIComponent(nominationId)}/checks/${encodeURIComponent(code)}`,
    { method: "PUT", body: JSON.stringify({ checked }) },
  );
}

export function whoAmI(
  signal?: AbortSignal,
): Promise<{
  role: Role;
  role_label: string;
  subject_id: string;
  account: SessionAccount | null;
  /* The category a Category Incharge is holding; null for every other role. */
  category: string | null;
  category_label: string | null;
  example_identity?: Identity;
  example_standing?: ProfileIn;
}> {
  return request("/api/session", { signal });
}

export async function signOut(): Promise<void> {
  try {
    await request<void>("/api/session", { method: "DELETE" });
  } finally {
    /* Whatever the server said, this browser is done with the token. */
    writeToken(null);
  }
}

export function listNominations(signal?: AbortSignal): Promise<NominationList> {
  return request<NominationList>("/api/nominations", { signal });
}

/* Replace a draft's content. The server keeps its own reading of every page the
   draft already holds, and a page left out of `payload.evidence` is taken off it. */
export function updateNomination(
  id: string,
  body: {
    category: string;
    title: string;
    description: string;
    payload: unknown;
    identity: Partial<Identity>;
    student_note: string;
    student_note_english: string;
    student_note_claims: string[];
    note_confirmed: boolean;
    not_checked?: NotCheckedIn[];
  },
): Promise<NominationSummary> {
  return request<NominationSummary>(`/api/nominations/${id}`, {
    method: "PUT",
    body: JSON.stringify({ ...body, identity: writableIdentity(body.identity) }),
  });
}

export function readNomination(id: string, signal?: AbortSignal): Promise<NominationDetail> {
  return request<NominationDetail>(`/api/nominations/${id}`, { signal });
}

/* The fields a student fills. `is_supplied`, `display_name` and `missing` are
   derived by the server and posting them back is refused by the closed schema -
   correctly, so they are dropped here rather than the schema being opened. */
export function writableIdentity(identity: Partial<Identity>): Record<string, string> {
  const keys = [
    "full_name",
    "registration_number",
    "programme",
    "school",
    "email",
    "phone",
    "photo",
  ] as const;
  return Object.fromEntries(keys.map((key) => [key, identity[key] ?? ""]));
}

/* Rewrites one note into English for the student to check. Nothing is stored:
   what comes back is a draft they accept or edit, and it reaches a reviewer only
   once it travels with a nomination they confirmed. */
export function polishNote(text: string): Promise<PolishedNote> {
  return request<PolishedNote>("/api/note/polish", {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}

/* Suggests a title and description from what the uploaded files say. Nothing is
   stored: the answer fills two form fields the student then owns. */
export function draftClaim(
  body: {
    category: string;
    readings: {
      document_type: string;
      fields: { name: string; value: string }[];
      /* The signed course, issuer and date /api/extract reported for this file,
         sent back as served. Only the drafter reads it. */
      signed?: { issuer: string; course: string; issued_on: string };
    }[];
  },
  signal?: AbortSignal,
): Promise<ClaimDraft> {
  return request<ClaimDraft>("/api/claim/draft", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });
}

export function createNomination(body: {
  category: string;
  title: string;
  /* The claim's description. Its own field, like the note: the server writes it
     into the saved payload, which is sealed and is not the student's to write. */
  description: string;
  payload: unknown;
  identity: Partial<Identity>;
  student_note: string;
  student_note_english: string;
  student_note_claims: string[];
  note_confirmed: boolean;
  not_checked?: NotCheckedIn[];
}): Promise<NominationSummary> {
  return request<NominationSummary>("/api/nominations", {
    method: "POST",
    body: JSON.stringify({ ...body, identity: writableIdentity(body.identity) }),
  });
}

/* `confirm` is sent explicitly rather than defaulted, and the server refuses the
   request without it. design rules §2, rule 6: every terminal action is chosen by
   a person, and the wire format should make that visible. */
export function actOnNomination(
  id: string,
  action: WorkflowAction,
  reason = "",
  /* The student's declaration when a document in this packet already backs an
     accepted nomination. Sent on the retry after they have written it, and
     recorded on the transition rather than in an editable field. Empty on every
     other submission, which is the case the server checks. */
  reuseNote = "",
  /* The deadline a hold gives the student, or the new one an extension sets, as a
     date (2026-10-02 - the end of that day in India). Empty for every other move. */
  holdUntil = "",
  /* What a reviewer typed before pressing "Write it properly": the few words the
     confirmed message was written from, kept with it so the writer learns how this
     reviewer writes. Empty when they wrote the message themselves. */
  noteFrom = "",
  /* On a student's send: reasons for documents the issuer's site could check and
     that were not checked, given in the box that stopped an earlier try. */
  notChecked: NotCheckedIn[] = [],
  /* On the Committee's pass to the Category Incharge only: which course, and how
     much of it. Refused by the server on every other move. */
  grant: Omit<Grant, "text"> | null = null,
): Promise<NominationSummary & { outcome: string }> {
  return request(`/api/nominations/${id}/actions`, {
    method: "POST",
    body: JSON.stringify({
      action,
      reason,
      confirm: true,
      reuse_note: reuseNote,
      hold_until: holdUntil,
      note_from: noteFrom,
      not_checked: notChecked,
      ...(grant ? { grant } : {}),
    }),
  });
}

/* A reviewer's few words written out for the student by the local model, checked
   on the server. Returns text only: the decision is still confirmed through
   actOnNomination. */
export function writeReviewNote(
  nominationId: string,
  action: WorkflowAction,
  text: string,
  /* What the Committee member has picked so far, when passing it on: a note that
     only says how much of the course is written from this rather than guessed. */
  grant: Omit<Grant, "text"> | null = null,
): Promise<WrittenNote> {
  return request<WrittenNote>("/api/review/note", {
    method: "POST",
    body: JSON.stringify({
      nomination_id: nominationId,
      action,
      text,
      ...(grant ? { grant } : {}),
    }),
  });
}

/* What the writer has kept of how this reviewer writes - their own lines only. */
export function getNoteStyle(): Promise<NoteStyle> {
  return request<NoteStyle>("/api/review/note-style");
}

export function forgetNoteStyleLine(id: number): Promise<{ forgotten: number }> {
  return request(`/api/review/note-style/${id}`, { method: "DELETE" });
}

export function forgetNoteStyle(): Promise<{ forgotten: number }> {
  return request("/api/review/note-style", { method: "DELETE" });
}

/* The browser sets its own multipart boundary, so Content-Type is deleted rather
   than overridden — setting it by hand produces a body the server cannot parse. */
export async function extractDocument(
  file: File,
  signal?: AbortSignal,
  /* A badge or share link the student gave for this certificate. The server opens
     it only on the issuer's own domains, and only when it is shaped like one
     certificate's page there. */
  link?: string,
  /* The Verify button: a certificate naming a verification site the portal has not
     used before is checked there before the answer comes back, which can take a
     minute (src/discovery/use.py). */
  verify = false,
): Promise<ExtractionResult> {
  const form = new FormData();
  form.append("file", file);
  if (link) form.append("link", link);
  if (verify) form.append("verify", "true");

  let response: Response;
  try {
    response = await fetch(`${BASE}/api/extract`, {
      method: "POST",
      body: form,
      headers: authHeaders(),
      signal,
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError("The assistant is not reachable.", 0);
  }

  if (!response.ok) throw await toError(response, "/api/extract");
  return (await response.json()) as ExtractionResult;
}

/* Attach one already-read page to a saved nomination, so a reviewer can open it
 * in place instead of downloading a merged PDF.
 *
 * Separate from `extractDocument` because the two happen at different times. A
 * student attaches evidence while the nomination is still a draft in the browser
 * and has no id yet; reading it is what fills the form in, and only when they
 * save does an id exist to hold the bytes against. So the file is held in the
 * page between the two and sent here afterwards. */
export async function attachEvidence(
  nominationId: string,
  file: File,
  signal?: AbortSignal,
): Promise<{ document_id: string }> {
  const form = new FormData();
  form.append("file", file);

  let response: Response;
  try {
    response = await fetch(
      `${BASE}/api/nominations/${encodeURIComponent(nominationId)}/evidence`,
      { method: "POST", body: form, headers: authHeaders(), signal },
    );
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError("The assistant is not reachable.", 0);
  }

  if (!response.ok) throw await toError(response, "/api/nominations/evidence");
  return (await response.json()) as { document_id: string };
}

/* The photograph is sent, reduced and re-encoded server-side, and comes back as a
   data URI. It is not stored by that call: it is held in the form until the
   student saves the draft it belongs to. */
export async function uploadPhoto(
  file: File,
  signal?: AbortSignal,
): Promise<{ photo: string; bytes: number; note: string }> {
  const form = new FormData();
  form.append("file", file);

  let response: Response;
  try {
    response = await fetch(`${BASE}/api/photo`, {
      method: "POST",
      body: form,
      headers: authHeaders(),
      signal,
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError("The assistant is not reachable.", 0);
  }

  if (!response.ok) throw await toError(response, "/api/photo");
  return (await response.json()) as { photo: string; bytes: number; note: string };
}

/* ----------------------------------------------------------------- evidence */

/* What is held against a nomination, and how to open it.
 *
 * The page cannot be dropped straight into an <iframe src="..."> because the
 * route needs the session header, and an iframe sends none. So it is fetched
 * like any other request and handed to the browser as a blob URL, which also
 * keeps the bytes out of any address bar or history entry. The caller owns the
 * URL and must revoke it. */
export function listEvidence(
  nominationId: string,
  signal?: AbortSignal,
): Promise<EvidenceList> {
  return request<EvidenceList>(`/api/nominations/${nominationId}/evidence`, { signal });
}

export async function openEvidence(
  nominationId: string,
  documentId: string,
  signal?: AbortSignal,
): Promise<string> {
  return URL.createObjectURL(await fetchEvidence(nominationId, documentId, signal));
}

/* The bytes of one held page, for a caller that decides for itself how to show
   them - the student's own uploads check the first bytes before anything is
   rendered (components/PageView.tsx). */
export async function fetchEvidence(
  nominationId: string,
  documentId: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const path = `/api/nominations/${nominationId}/evidence/${documentId}`;
  const response = await fetch(`${BASE}${path}`, {
    headers: authHeaders(),
    signal,
  });
  if (!response.ok) throw await toError(response, path);
  return response.blob();
}

/* A picture of an issuer's page, from the `image_url` the server named for it.
 *
 * Fetched with the session header and handed back as a blob URL, for the reason a
 * held page is: the route is authorized and an <img src> sends no header. Only a
 * path this API serves is accepted, so a URL arriving in a payload cannot aim the
 * session header anywhere else. The caller owns the URL and must revoke it. */
export async function openCapture(imageUrl: string, signal?: AbortSignal): Promise<string> {
  if (!/^\/api\/(captures|nominations\/[^/]+\/captures)\/[^/]+$/.test(imageUrl)) {
    throw new ApiError("That picture is not one this system holds.", 400);
  }
  const response = await fetch(`${BASE}${imageUrl}`, { headers: authHeaders(), signal });
  if (!response.ok) throw await toError(response, imageUrl);
  return URL.createObjectURL(await response.blob());
}

/* ------------------------------------------------------ the decision sheet */

/* The workbook a Category Incharge hands to the Examination and Attendance
 * departments: every settled nomination in the category they hold.
 *
 * Fetched with the session header and handed over as a blob, the same way
 * evidence is, because the route is authorized and a bare <a href> sends no
 * header. The caller owns the URL and must revoke it. */
export async function downloadDecisions(
  signal?: AbortSignal,
): Promise<{ url: string; filename: string; count: number }> {
  const path = "/api/decisions.xlsx";
  const response = await fetch(`${BASE}${path}`, { headers: authHeaders(), signal });
  if (!response.ok) throw await toError(response, path);

  /* The server names the file in Content-Disposition. Falling back rather than
     parsing loosely: a wrong filename is a nuisance, a thrown parser is a dead
     button. */
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  return {
    url: URL.createObjectURL(await response.blob()),
    filename: match ? match[1] : "edurev-decisions.xlsx",
    count: Number(response.headers.get("X-Decision-Count") ?? 0),
  };
}

/* ---------------------------------------------------------------- admin panel */

/* The internal team's benefit catalogue. Every one of these hits a route that
   requires the admin role on the server, so a student who reaches this code by
   any means gets a 403 rather than data — the screen is not the control. */

export async function listAdminCategories(signal?: AbortSignal): Promise<AdminCategoryList> {
  return request<AdminCategoryList>("/api/admin/categories", { signal });
}

export async function listBenefits(
  category?: string | null,
  includeRetired = false,
  signal?: AbortSignal,
): Promise<BenefitList> {
  const query = new URLSearchParams();
  if (category) query.set("category", category);
  if (includeRetired) query.set("include_retired", "true");
  const suffix = query.toString();
  return request<BenefitList>(`/api/admin/benefits${suffix ? `?${suffix}` : ""}`, { signal });
}

export async function createBenefit(body: BenefitInput): Promise<Benefit> {
  return request<Benefit>("/api/admin/benefits", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function updateBenefit(
  benefitId: string,
  changes: Partial<BenefitInput> & { reason?: string },
): Promise<Benefit> {
  return request<Benefit>(`/api/admin/benefits/${benefitId}`, {
    method: "PUT",
    body: JSON.stringify(changes),
  });
}

/* Removes the benefit from the active catalogue. The row is kept on the server so
   that a nomination submitted against it still resolves, and so this is
   recoverable — `restoreBenefit` is the undo. */
export async function retireBenefit(benefitId: string, reason = ""): Promise<{ retired: boolean }> {
  return request<{ retired: boolean }>(`/api/admin/benefits/${benefitId}`, {
    method: "DELETE",
    body: JSON.stringify({ reason }),
  });
}

export async function restoreBenefit(benefitId: string, reason = ""): Promise<Benefit> {
  return request<Benefit>(`/api/admin/benefits/${benefitId}/restore`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export async function benefitHistory(
  benefitId: string,
  signal?: AbortSignal,
): Promise<BenefitHistory> {
  return request<BenefitHistory>(`/api/admin/benefits/${benefitId}/history`, { signal });
}

export async function seedCatalogue(): Promise<{ seeded: number; note: string }> {
  return request<{ seeded: number; note: string }>("/api/admin/seed", { method: "POST" });
}

/* -------------------------------------------------------------- discovery */

export function listDiscovered(signal?: AbortSignal): Promise<DiscoveryList> {
  return request<DiscoveryList>("/api/admin/discovery", { signal });
}

export function runDiscovery(body: DiscoveryRunInput): Promise<DiscoveryRunResult> {
  return request<DiscoveryRunResult>("/api/admin/discovery/run", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/* Sends confirm=true only because the person pressed the confirming button: the
 * server refuses a review without it. */
export function reviewDiscovered(
  recipeId: string,
  approve: boolean,
  reason: string,
): Promise<{ recipe: DiscoveredRecipe }> {
  return request<{ recipe: DiscoveredRecipe }>(`/api/admin/discovery/${recipeId}/review`, {
    method: "POST",
    body: JSON.stringify({ approve, confirm: true, reason }),
  });
}

/* ------------------------------------------------------ admin: people and access
 *
 * Who may sign in to which desk. A one-time setup code is generated by the server
 * and returned once, by `createAccount` and `issueNewCode`; nothing can read one
 * back. The person uses it to choose their password. */

export async function listAccounts(signal?: AbortSignal): Promise<AccountList> {
  return request<AccountList>("/api/admin/accounts", { signal });
}

export async function createAccount(body: AccountInput): Promise<IssuedCode> {
  return request<IssuedCode>("/api/admin/accounts", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function updateAccount(
  loginId: string,
  changes: { display_name?: string; designation?: string; department?: string },
): Promise<{ account: Account }> {
  return request<{ account: Account }>(`/api/admin/accounts/${encodeURIComponent(loginId)}`, {
    method: "PATCH",
    body: JSON.stringify(changes),
  });
}

/* Resets the account: a new setup code, the password cleared, the person signed
 * out everywhere. They use the new code to choose a new password. */
export async function issueNewCode(loginId: string): Promise<IssuedCode> {
  return request<IssuedCode>(`/api/admin/accounts/${encodeURIComponent(loginId)}/code`, {
    method: "POST",
    body: JSON.stringify({ confirm: true }),
  });
}

export async function setAccountActive(
  loginId: string,
  active: boolean,
): Promise<{ account: Account }> {
  return request<{ account: Account }>(
    `/api/admin/accounts/${encodeURIComponent(loginId)}/active`,
    { method: "POST", body: JSON.stringify({ active, confirm: true }) },
  );
}

/* What the server refused - wrong passwords and codes, locks, floods, drafts
   changed in the browser - for the Internal Team's security panel. Handles only,
   never a password or a code. */
export function listSecurityEvents(
  limit = 200,
  signal?: AbortSignal,
): Promise<SecurityEvents> {
  return request<SecurityEvents>(`/api/admin/security-events?limit=${limit}`, { signal });
}

export async function accountHistory(
  loginId: string,
  signal?: AbortSignal,
): Promise<{ login_id: string; entries: AccountAudit[] }> {
  return request(`/api/admin/accounts/${encodeURIComponent(loginId)}/history`, { signal });
}

/* ------------------------------------------- Head of Department routing profiles
 *
 * One interface, two doors: a Head of Department editing their own profile, and
 * the Internal Team editing one for them. The profile screen is written against
 * the interface, so it is one component whoever holds it. */

export interface HodProfileApi {
  load(signal?: AbortSignal): Promise<{ profile: HodProfile }>;
  setDomains(domains: string[]): Promise<{ profile: HodProfile }>;
  addCourse(code: string, name: string): Promise<{ profile: HodProfile }>;
  removeCourse(code: string): Promise<{ profile: HodProfile }>;
  previewStatement(text: string): Promise<{ reading: StatementReading }>;
  addStatement(text: string): Promise<{ profile: HodProfile }>;
  removeStatement(statementId: string): Promise<{ profile: HodProfile }>;
}

function profileApi(base: string, load: string): HodProfileApi {
  return {
    load: (signal) => request(load, { signal }),
    setDomains: (domains) =>
      request(`${base}/domains`, { method: "PUT", body: JSON.stringify({ domains }) }),
    addCourse: (code, name) =>
      request(`${base}/courses`, { method: "POST", body: JSON.stringify({ code, name }) }),
    removeCourse: (code) =>
      request(`${base}/courses/${encodeURIComponent(code)}`, { method: "DELETE" }),
    previewStatement: (text) =>
      request(`${base}/statements/preview`, { method: "POST", body: JSON.stringify({ text }) }),
    addStatement: (text) =>
      request(`${base}/statements`, { method: "POST", body: JSON.stringify({ text }) }),
    removeStatement: (statementId) =>
      request(`${base}/statements/${encodeURIComponent(statementId)}`, { method: "DELETE" }),
  };
}

/* The signed-in Head of Department's own profile. */
export const ownProfileApi: HodProfileApi = profileApi("/api/hod/profile", "/api/hod/profile");

/* A Head of Department's profile, edited by the Internal Team. The load reads
   the overview and picks this one out: there is no per-person read for the team,
   because the overview already carries every profile. */
export function adminProfileApi(loginId: string): HodProfileApi {
  const base = `/api/admin/hods/${encodeURIComponent(loginId)}`;
  const api = profileApi(base, "/api/admin/routing");
  return {
    ...api,
    load: async (signal) => {
      const overview = await fetchRoutingOverview(signal);
      const found = overview.hods.find((hod) => hod.login_id === loginId);
      if (!found) throw new ApiError("That Head of Department is not in the directory.", 404);
      return {
        profile: {
          ...found,
          capacity: overview.capacity,
          domain_catalogue: overview.domain_catalogue,
        },
      };
    },
  };
}

export function fetchRoutingOverview(signal?: AbortSignal): Promise<RoutingOverview> {
  return request<RoutingOverview>("/api/admin/routing", { signal });
}

/* A student's own Head of Department, or none. Sent with confirm=true because the
   person pressed the confirming button: the server refuses it without. */
export function setAllocation(
  studentLoginId: string,
  hodLoginId: string | null,
): Promise<{ allocation: unknown }> {
  return request(`/api/admin/accounts/${encodeURIComponent(studentLoginId)}/allocation`, {
    method: "PUT",
    body: JSON.stringify({ hod_login_id: hodLoginId, confirm: true }),
  });
}

/* ---------------------------------------------------------------- analytics */

/* The analytics desks: a Head of Department, the Head of School and the
   Coordinator of School. The server decides each caller's reach from the session;
   nothing sent from here can widen it. */

function filterQuery(filters: AnalyticsFilters, extra: Record<string, string> = {}): string {
  const query = new URLSearchParams();
  query.set("period", filters.period);
  if (filters.period === "custom") {
    if (filters.from) query.set("from", filters.from);
    if (filters.to) query.set("to", filters.to);
  }
  for (const value of filters.categories) query.append("category", value);
  for (const value of filters.departments) query.append("department", value);
  for (const value of filters.outcomes) query.append("outcome", value);
  for (const [key, value] of Object.entries(extra)) if (value) query.set(key, value);
  return query.toString();
}

export function fetchAnalytics(
  filters: AnalyticsFilters,
  signal?: AbortSignal,
): Promise<AnalyticsOverview> {
  return request<AnalyticsOverview>(`/api/analytics/overview?${filterQuery(filters)}`, { signal });
}

export function fetchAnalyticsStudents(
  filters: AnalyticsFilters,
  search: string,
  signal?: AbortSignal,
): Promise<{ students: StudentRow[]; total: number }> {
  return request(`/api/analytics/students?${filterQuery(filters, { query: search })}`, { signal });
}

export function fetchStudentRecord(registration: string): Promise<StudentRecord> {
  return request<StudentRecord>(`/api/analytics/students/${encodeURIComponent(registration)}`);
}

export function writeAnalyticsSummary(filters: AnalyticsFilters): Promise<Summary> {
  return request<Summary>("/api/analytics/reasons/summary", {
    method: "POST",
    body: JSON.stringify({
      period: filters.period,
      from: filters.period === "custom" ? filters.from || null : null,
      to: filters.period === "custom" ? filters.to || null : null,
      categories: filters.categories,
      departments: filters.departments,
      outcomes: filters.outcomes,
    }),
  });
}

export function askAnalytics(question: string): Promise<AssistantAnswer> {
  return request<AssistantAnswer>("/api/analytics/ask", {
    method: "POST",
    body: JSON.stringify({ question }),
  });
}

/* A report as a file. Fetched with the session header and handed over as a blob,
   the way the decision sheet is, because a bare link sends no header. The caller
   saves it and must revoke the URL. */
async function fetchFile(
  path: string,
  fallback: string,
): Promise<{ url: string; filename: string; rows: number }> {
  const response = await fetch(`${BASE}${path}`, { headers: authHeaders() });
  if (!response.ok) throw await toError(response, path);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  return {
    url: URL.createObjectURL(await response.blob()),
    filename: match ? match[1] : fallback,
    rows: Number(response.headers.get("X-Report-Rows") ?? 0),
  };
}

export function downloadReport(
  kind: string,
  format: "xlsx" | "csv",
  style: "designed" | "plain",
  filters: AnalyticsFilters,
): Promise<{ url: string; filename: string; rows: number }> {
  const query = filterQuery(filters, { kind, format, style });
  return fetchFile(`/api/analytics/report?${query}`, `edurev-${kind}.${format}`);
}

export function downloadAssistantFile(
  token: string,
): Promise<{ url: string; filename: string; rows: number }> {
  return fetchFile(`/api/analytics/files/${encodeURIComponent(token)}`, "edurev-report.xlsx");
}

/* Hand a fetched file to the browser as a download, then let go of it. */
export function saveFile(file: { url: string; filename: string }): void {
  const anchor = document.createElement("a");
  anchor.href = file.url;
  anchor.download = file.filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(file.url);
}
