/* Shapes returned by the FastAPI layer.
 *
 * These mirror src/api/serialize.py by hand. That is a deliberate cost: the
 * alternative is generating them from the OpenAPI schema, which adds a build step
 * and a generated file nobody reads, for an API with five endpoints. If the two
 * drift, the type error appears at the call site rather than at runtime.
 */

export type RequirementStatus = "met" | "unmet" | "unknown" | "not_applicable" | "advisory";

export type EligibilityStatus =
  | "eligible"
  | "not_yet_eligible"
  | "indeterminate"
  | "criteria_pending";

export type FlagKind =
  | "guide_discrepancy"
  | "missing_input"
  | "sanity_bound"
  | "document_integrity"
  | "deadline"
  | "policy_caveat";

export type Necessity = "required" | "conditional" | "recommended";
export type Provenance = "published" | "derived" | "provisional";

export type ReviewReason =
  | "flag_raised"
  | "unknown_criterion"
  | "missing_document"
  | "unpublished_expectation"
  | "source_check"
  | "cross_document_only";

export interface Flag {
  kind: FlagKind;
  code: string;
  message: string;
  source: string;
}

export interface Requirement {
  code: string;
  description: string;
  status: RequirementStatus;
  detail: string;
  applies_when: string;
  gates_eligibility: boolean;
  /* The ledger columns. Strings, because they carry their unit: "7.50",
     "65.0%", "Rs 5,000", "yr 3+". The gap always reads as a distance to close
     — the phrasing is decided in the rule engine, not here. */
  threshold: string;
  observed: string;
  gap: string;
}

export interface EligibilityRow {
  category: string;
  label: string;
  status: EligibilityStatus;
  is_eligible: boolean;
  requirements: Requirement[];
  unmet_reasons: string[];
  benefits: string[];
  advisories: string[];
  flags: Flag[];
}

/* Not every requirement is a file. Recognition of Prior Learning turns on values
   the University already holds, so the portal must be able to ask for a stated
   figure instead of an upload — and must never show a gap for an exam the student
   cannot sit yet. */
export type EvidenceKind = "upload" | "academic_record" | "future_event";

export interface DocumentRequirement {
  code: string;
  label: string;
  necessity: Necessity;
  provenance: Provenance;
  condition: string;
  serves_requirement: string;
  note: string;
  is_authoritative: boolean;
  evidence_kind: EvidenceKind;
  is_upload: boolean;
  /* True when Stage A can recognise a file as answering this. Twenty of the
     forty-odd checklist codes cannot be typed by any classifier, so an upload
     never ticks them - the student marks those as held instead. */
  is_machine_readable: boolean;
  is_supplyable_now: boolean;
}

export interface Packet {
  category: string;
  label: string;
  required: DocumentRequirement[];
  supplied: DocumentRequirement[];
  missing: DocumentRequirement[];
  not_applicable: DocumentRequirement[];
  /* Conditions nobody could have met yet. Held apart from `missing` so a student
     is never shown a gap where they have made no mistake. */
  pending: DocumentRequirement[];
  flags: Flag[];
  completeness_count: number;
  completeness_ratio: number;
  stated_on_record: DocumentRequirement[];
  needs_no_upload: boolean;
  /* How each supplied entry was established: `read` is a file the system typed,
     `stated` is a file the student uploaded against that row. Counted the same,
     rendered apart — showing the student's assignment as a reading overstates it. */
  read: DocumentRequirement[];
  stated: DocumentRequirement[];
  /* What the bar counts. Requirements no file can satisfy are excluded, so the
     meter reaches 100 % — a bar that cannot reads as "you have done nothing". */
  upload_required: DocumentRequirement[];
  upload_supplied: DocumentRequirement[];
  upload_ratio: number;
  /* Values the University already holds and has not been given yet. Listed, and
     deliberately never in the bar. */
  on_record_outstanding: DocumentRequirement[];
}

export interface ReviewItem {
  code: string;
  prompt: string;
  reason: ReviewReason;
  origin: string;
  where: string;
  rank: number;
}

/* No decision field here, and none is coming. The committee records its decision
   in UMS; this worklist only says where to look. */
export interface Review {
  category: string;
  label: string;
  items: ReviewItem[];
  needs_a_person: number;
  is_clear: boolean;
  documents_supplied: number;
  documents_applicable: number;
  categories_evaluated: number;
  by_reason: Record<string, number>;
}

export interface CourseMatch {
  course_code: string;
  title: string;
  score: number;
  rank: number;
}

export interface Mapping {
  matches: CourseMatch[];
  retriever?: string;
  corpus_is_catalogue?: boolean;
  reportable: boolean;
  blocking_reasons: string[];
  note?: string;
}

export interface NoteLink {
  url: string;
  host: string;
  label: string;
}

/* The student's note with its addresses and times lifted out. `text` is what the
   student typed, unchanged - nothing on either side rewrites it. */
export interface NoteReading {
  /* The text a reviewer reads. Once a nomination is saved this is the English
     version the student confirmed, not what they first typed. */
  text: string;
  links: NoteLink[];
  times: string[];
  has_pointers: boolean;
  /* Both present only on a saved nomination: what the student actually typed,
     kept so a reviewer can always see it under the English. */
  original?: string;
  was_rewritten?: boolean;
  /* Scan points over the English, for a note long enough to need them. An index,
     never a replacement - the text below them is what a claim is checked against. */
  claims?: string[];
}

/* One note put through the rewriter. `english` is always usable: it is the
   rewrite when the check passed, and the student's own text when it did not. */
export interface PolishedNote {
  original: string;
  english: string;
  source_language: string;
  provider: string;
  uncertain: string[];
  claims: string[];
  rewritten: boolean;
  changed: boolean;
  lost: string[];
  error: string | null;
}

/* One published bar a nomination misses, or one caution that stops nothing, in
   the words the student reads. `short` fits on a category tile. `missing` is a
   figure the profile does not hold yet rather than one that misses the bar. */
export interface GateReason {
  code: string;
  text: string;
  short: string;
  where: "profile" | "claim";
  missing: boolean;
}

/* Whether a nomination may be saved and sent (src/eligibility/gate.py). The
   server decides it and the send route checks it again; this is what the
   student is shown. `is_closed` is true only when a figure already given misses
   a bar - a blank one leaves the category open until it is filled in. */
export interface SubmissionGate {
  category: string;
  can_apply: boolean;
  is_closed: boolean;
  reasons: GateReason[];
  cautions: GateReason[];
}

export interface OpenCategoriesResponse {
  categories: Record<string, SubmissionGate>;
}

export interface PrepareResponse {
  claimed_category: string;
  eligibility: EligibilityRow[];
  /* Absent on a draft saved before 26 September 2026. */
  gate?: SubmissionGate;
  packet: Packet;
  review: Review;
  note?: NoteReading;
  mapping: Mapping | null;
  /* Added by the student portal when it saves, not by /api/prepare: what was read
     out of each attached document, so a reviewer sees the values and the issuer
     link beside the page itself. */
  evidence?: ExtractionResult[];
  /* Why a document the issuer's site could check was not checked, in the student's
     words, by document id. Written by the server from the save's own field. */
  not_checked?: Record<string, NotCheckedEntry>;
  /* The claim's description as the student saved it. Written by the server from
     the save's own field; absent when the box was left empty, and on a draft saved
     before 8 October 2026. */
  description?: string;
  /* The claim the eligibility was computed from - level, course, amounts, hours -
     without its title, description and note, which travel on their own. Absent on
     a draft saved before 8 October 2026. */
  claim?: Partial<AchievementIn>;
  /* A Grade Upgradation level the student typed because the table had none that
     fits, kept for the decision to learn from. Null when nothing was typed. */
  typed_grade_up?: { route: string; level: string } | null;
  verification_points?: CheckPoint[];
  disclaimer: string;
}

/* One reason a student gave for a document the issuer's site did not check. */
export interface NotCheckedEntry {
  reason: string;
  detail: string;
}

/* The reasons a student may pick from, served by the server so the words a reviewer
   reads are the ones its tests check (src/verification/not_checked.py). */
export interface NotCheckedReasons {
  reasons: { code: string; text: string }[];
  other: string;
  min_other_chars: number;
  max_detail_chars: number;
}

/* A document a send stopped for: the issuer's site could check it, and it is
   neither checked nor explained. */
export interface UncheckedDocument {
  document_id: string;
  document_type: string;
  attached_for?: string | null;
  issuer: string;
  identifier: string;
}

export interface CategoryOption {
  value: string;
  label: string;
}

/* One course the system actually holds. `described` is the honest half: a
   course with no syllabus text can still be picked, but a mapping against it is
   a title match rather than a comparison of what the courses teach. */
export interface CourseOption {
  code: string;
  title: string;
  credits: number | null;
  described: boolean;
}

export interface CoursesResponse {
  courses: CourseOption[];
  is_catalogue: boolean;
}

export interface CategoriesResponse {
  documented: CategoryOption[];
  criteria_pending: CategoryOption[];
  note: string;
}

/* Every optional field is genuinely optional. A blank value means "not supplied",
   which the engine reports as INDETERMINATE — never as ineligible. */
export interface ProfileIn {
  student_id?: string;
  cgpa?: number | null;
  attendance_excluding_bonus?: number | null;
  attendance_excluding_bonus_and_duty_leave?: number | null;
  year_of_study?: number | null;
  programme_duration_years?: number;
  current_term_number?: number | null;
  active_backlogs?: number | null;
  has_indiscipline_record?: boolean | null;
  rpl_applications_this_term?: number;
  passport_valid_months_beyond_stay?: number | null;
}

export interface AchievementIn {
  category: string;
  title?: string;
  description?: string;
  revenue_amount_inr?: number | null;
  is_family_business_income?: boolean | null;
  end_term_exam_appeared?: boolean | null;
  stipend_amount_inr?: number | null;
  duration_months?: number | null;
  seeks_duty_leave?: boolean;
  seeks_full_course_equivalence?: boolean;
  community_service_hours?: number | null;
  organization_has_80g_registration?: boolean | null;
  has_geotagged_evidence?: boolean | null;
  duty_leave_days_requested?: number | null;
  is_competitive_exam?: boolean | null;
  stay_duration_months?: number | null;
  final_marksheet_issued?: boolean | null;
  /* RPL: true when the claim rests wholly on the academic record, which means
     there is no document to upload and none is asked for. */
  rests_on_academic_record?: boolean;
  claimed_course_code?: string;
  /* Grade Upgradation: which of the nine tabled achievements this is, and its
     level within that row. Both decide the benefit, so neither is optional to
     the answer even though both are optional to the request. */
  grade_up_route?: string;
  grade_up_level?: string;
  /* Anything the documents cannot say: where the work happened, which minute of a
     recording matters, which credit belongs to which client. */
  student_note?: string;
}

export interface GradeUpRoute {
  value: string;
  label: string;
  levels: string[];
}

export interface GradeUpRoutesResponse {
  routes: GradeUpRoute[];
  note: string;
}

/* Words students typed that the Committee accepted, per route ("other" included). */
export interface LearnedLevel {
  level: string;
  accepted: number;
}

export interface GradeUpLearnedResponse {
  learned: Record<string, LearnedLevel[]>;
}

export interface PrepareRequest {
  profile: ProfileIn;
  achievement: AchievementIn;
  supplied_document_codes: string[];
  /* Requirements the student uploaded a file against, row by row. Not a reading. */
  stated_document_codes?: string[];
  include_mapping?: boolean;
  mapping_top_k?: number;
}


/* ------------------------------------------------------------------ portals */

export type Role = "student" | "committee" | "incharge" | "admin" | "hos" | "cos";

/* ------------------------------------------------------- admin: the catalogue */

/* Where a benefit row came from. `published` means transcribed from the Manual or
   the Criteria Cheat Sheet; `admin_entered` means the internal team added it here.
   The distinction is shown on screen because a row claiming the Manual says
   something, without naming where, is the shape a mistake takes in this panel. */
export type BenefitProvenance = "published" | "admin_entered";

export type BenefitAction = "created" | "updated" | "retired" | "restored";

export interface Benefit {
  benefit_id: string;
  category: string;
  title: string;
  description: string;
  criteria_summary: string;
  provenance: BenefitProvenance;
  source_reference: string;
  is_active: boolean;
  /* True when a row says `published` but names no document. Not an error, and
     shown rather than hidden. */
  needs_source: boolean;
  created_at: string;
  updated_at: string;
}

export interface BenefitList {
  benefits: Benefit[];
  count: number;
  category: string | null;
  note: string;
}

export interface AdminCategory {
  category: string;
  label: string;
  active_count: number;
  total_count: number;
  retired_count: number;
  /* Why this category is empty, when it is. Three of them have no published
     criteria at all, which is a finding rather than an oversight. */
  note: string;
}

export interface AdminCategoryList {
  categories: AdminCategory[];
  total_active: number;
  total_retired: number;
}

export interface BenefitAudit {
  audit_id: number;
  benefit_id: string;
  action: BenefitAction;
  actor_role: Role;
  actor_id: string;
  at: string;
  field_changed: string;
  before: string;
  after: string;
  reason: string;
}

export interface BenefitHistory {
  benefit: Benefit;
  history: BenefitAudit[];
}

export interface BenefitInput {
  category: string;
  title: string;
  description: string;
  criteria_summary: string;
  provenance: BenefitProvenance;
  source_reference: string;
}

export type Stage =
  | "draft"
  | "committee_review"
  | "incharge_review"
  | "accepted"
  | "returned"
  | "rejected"
  | "on_hold";

export type WorkflowAction =
  | "submit"
  | "approve"
  | "return"
  | "reject"
  | "reopen"
  | "hold"
  | "extend";

/* A nomination the Committee put on hold: what it asked the student to add, and
   the deadline. After the deadline the student can no longer send it back, and the
   reviewer decides - nothing moves on its own. */
export interface HoldInfo {
  until: string;
  until_label: string;
  ended: boolean;
  days_left: number;
  asked: string;
  /* Whether the student has already been told this deadline passed, so the box that
     says so opens once (endedHolds.ts). Sent to the student only. */
  told?: boolean;
}

/* What another desk may be shown about a person: who they are and what they hold.
   Looked up from the account at read time; the event log itself keeps handles. */
export interface PersonCard {
  name: string;
  designation: string;
  department: string;
  /* True while the account signs in with its published demo code, so nothing done
     with it proves who did it. */
  is_demo: boolean;
}

/* The signed-in person, from the account the Internal Team issued. Null for a
   session opened through the developer door with a handle no account holds. */
export interface SessionAccount extends PersonCard {
  login_id: string;
}

export interface SessionResponse {
  token: string;
  role: Role;
  role_label: string;
  subject_id: string;
  account: SessionAccount | null;
  /* The category a Category Incharge signed in to hold, and null for every other
     role. There is one Incharge per category, so this is the scope of everything
     that session can see and every action it can take. Fixed for the life of the
     token: holding another category means signing in again. */
  category: string | null;
  category_label: string | null;
  /* A worked example for this handle, held in the repository as a fixture. Not a
     University record: nothing in this system reads one. */
  example_identity?: Identity;
  /* The standing that goes with that example - CGPA, attendance, term. Separate
     from the identity because an identity holds no history, and absent for any
     handle with no fixture, which is the production path. */
  example_standing?: ProfileIn;
  note: string;
}

/* One thing a reviewer confirms, and the source they confirm it against. Short
   by design: this is read in a column beside the evidence, not in prose. */
export interface CheckPoint {
  code: string;
  label: string;
  against: string;
  value: string;
  /* Present when the system already made this comparison itself - the record, the
     names printed across the packet, or the issuer's own answer. Such a point
     carries no checkbox: asking a reviewer to tick what has been compared for them
     is the work this was meant to remove. Settled is never approved; the reviewer
     can still open the source and disagree. */
  settled_by?: string;
  settled_value?: string;
}

/* Who ticked a point and when. Carried so the Category Incharge reads what the
   Standing Committee already confirmed rather than confirming it again. */
export interface CheckRecord {
  role: string;
  role_label: string;
  by: string;
  at: string;
  /* Who confirmed it, sent to reviewers only. Absent or null otherwise. */
  person?: PersonCard | null;
}

/* The Standing Committee's latest approval, as the Category Incharge reads it. */
export interface CommitteePass {
  /* Null when the handle has no account; the screen then says only "the Standing
     Committee". */
  person: PersonCard | null;
  at: string;
  note: string;
}

export interface NominationSummary {
  id: string;
  student_id: string;
  stage: Stage;
  stage_label: string;
  category: string;
  title: string;
  reason: string;
  created_at: string;
  updated_at: string;
  /* What the server says this role may do from this stage. The buttons are drawn
     from this rather than from a rule restated in the browser, so the interface
     cannot offer a move the API would refuse. */
  available_actions: WorkflowAction[];
  identity: Identity;
  /* Reviewers only: which Committee member passed this on. Absent for a student,
     null when the Committee has not passed it. */
  passed_by?: CommitteePass | null;
  /* Which Head of Department has it and why (reviewers), or where it is (the
     student - never who). Null for a nomination nobody routed. */
  routing?: RoutingSummary | null;
  /* While on hold: what was asked and by when. Null at every other stage. */
  hold?: HoldInfo | null;
  /* What the Committee granted when it passed this on - the course and how much of
     it - with the line the Incharge reads. Null until then. */
  granted?: Grant | null;
  /* Reviewers only: the CGPA the student stated, for the list. Null when none was
     stated; absent on a student's own rows. */
  stated_cgpa?: number | null;
}

/* How much of the course the Committee exempts (src/workflow/grant.py). */
export type Exemption = "course" | "all_ca" | "some_ca" | "none";

export interface Grant {
  exemption: Exemption;
  course: string;
  cas: number[];
  text: string;
}

export interface HistoryEntry {
  actor_role: Role;
  actor_label: string;
  /* The staff member behind the handle, for reviewers only. */
  actor?: PersonCard | null;
  action: WorkflowAction;
  from_stage: string;
  to_stage: string;
  reason: string;
  at: string;
  line: string;
}

/* One earlier nomination that already holds a document in this packet.
 *
 * `same_student` is how much this record says about whose it was, and it is
 * deliberately the whole of it: "their own" and "someone else's" mean different
 * things to a reviewer while neither needs a name (design rules §2, rule 8).
 *
 * Every sentence shown to a person is built on the server, where the wording test
 * in tests/test_claim_ledger.py sweeps it for verdict language. The browser lays
 * these out; it does not phrase them. */
export interface PriorUse {
  nomination_id: string;
  category: string;
  outcome: Stage;
  outcome_label: string;
  recorded_at: string;
  settled_at: string;
  matched_on: "content_hash" | "credential_id";
  matched_on_label: string;
  same_student: boolean;
  detail: string;
}

export interface DocumentClaimHistory {
  document_id: string;
  label: string;
  has_prior_use: boolean;
  headline: string;
  uses: PriorUse[];
}

/* What the documents in one packet have already been claimed for.
 *
 * A record, not a rule. The published criteria do not say whether one achievement
 * may support more than one benefit (docs/data_gaps.md §7), so `note` carries that
 * limit and the interface never renders this as a problem to be resolved. */
export interface PriorClaimReport {
  documents: DocumentClaimHistory[];
  note: string;
}

/* The holder name printed on each document in one packet, and how the names
 * relate. Everything here is a comparison and none of it is a finding: a
 * difference between two documents is something a reviewer confirms, never a
 * judgement this system has made about either of them.
 *
 * `agreement` distinguishes an outright difference from the ordinary ways one
 * person's name is printed by two issuers - surname first, an initial, a middle
 * name one of them omits. Only "different" raises a flag, because a panel that
 * warns about "SANDHWAR ISHAAN" against "Ishaan Sandhwar" is one a reviewer
 * learns to skip. */
export type NameAgreement =
  | "same"
  | "order_differs"
  | "initials_match"
  | "partial"
  | "different";

export interface NameReading {
  source_label: string;
  printed: string;
  confidence: number;
  /* False where the read was too uncertain to compare. Shown, never counted. */
  is_comparable: boolean;
}

export interface NamePair {
  left: string;
  left_printed: string;
  right: string;
  right_printed: string;
  agreement: NameAgreement;
  is_consistent: boolean;
  /* Why two names that are not identical usually differ. Rendered with the pair
     so the reviewer reads a difference as something to check. */
  note: string;
}

export interface NameCheck {
  readings: NameReading[];
  pairs: NamePair[];
  is_consistent: boolean;
  has_anything_to_show: boolean;
  compared: number;
  note: string;
}

/* One of the five UMS items, already compared against the record this system
   holds. `matched` means two values agreed - never that a nomination is approved
   and never that a document is genuine. */
export type MatchOutcome = "matched" | "differs" | "not_stated" | "no_record";

export interface FieldMatch {
  field: string;
  label: string;
  stated: string;
  on_record: string;
  outcome: MatchOutcome;
  /* True where a reviewer still has to open the record themselves. */
  needs_a_person: boolean;
  note: string;
}

export interface RecordMatch {
  fields: FieldMatch[];
  summary: {
    matched: number;
    total: number;
    needs_a_person: string[];
    /* No record reached this system for this handle: every manual prompt stands. */
    no_record_available: boolean;
  };
  /* Which record the comparison ran against. "demo" is the fixture this prototype
     holds; it becomes "ums" when the Division grants a read and the seam changes.
     Every badge built on this comparison names the record by it. */
  record_source?: RecordSource;
  source_note: string;
  /* The record's own photograph, a small JPEG data URI. Empty until the seam reads
     UMS; absent from an older build. */
  photo?: string;
}

export type RecordSource = "demo" | "ums";

export interface NominationDetail extends NominationSummary {
  payload: PrepareResponse | Record<string, never>;
  verify_in_ums: VerifyPrompt[];
  /* Absent on a nomination served by an older build, so every reader checks. */
  record_match?: RecordMatch;
  /* The reviewer's worklist for this nomination, and what has been ticked on it. */
  verification_points: CheckPoint[];
  checks: Record<string, CheckRecord>;
  prior_claims: PriorClaimReport;
  /* Absent on a nomination served by an older build, so the panel checks for it. */
  name_check?: NameCheck;
  /* The issuer pages this system opened for this packet's documents, from the
     server's own copies. Absent on a nomination served by an older build. */
  issuer_captures?: IssuerCapture[];
  history: HistoryEntry[];
}

export interface NominationList {
  role: Role;
  nominations: NominationSummary[];
  queue_note: string;
}

export interface ExtractedField {
  name: string;
  label?: string;
  category?: string;
  value: string | null;
  confidence: number;
  evidence: string;
  needs_review: boolean;
}

/* What an issuing authority can be asked about one document.
 *
 * Every string a reviewer reads is computed on the server, where the hard-rule
 * test in tests/test_verification.py checks the wording. Nothing here is
 * re-phrased in the browser: a second copy of these sentences would be a second
 * copy no test guards (design rules §2, rule 2). */
export interface IssuerLink {
  url: string;
  instruction: string;
  is_search_form: boolean;
  /* The address was read out of the QR code printed on the certificate. */
  from_qr?: boolean;
  /* Where the address came from: built from an identifier, the QR code, a link
     printed on the certificate, or a link the student gave. */
  source?: "built" | "qr_code" | "printed" | "given";
}

/* A picture of the issuer's own page, taken when this system opened it.
 *
 * Metadata only: the image is fetched from `image_url` with the session header,
 * like a held page. On the student's upload that route serves the student's own
 * copy; on a nomination it serves the server's copy, which is the one a reviewer
 * is shown - never anything carried in the draft's payload. `caption` is phrased
 * on the server and says which marks on the picture this system drew. */
export interface IssuerCapture {
  document_id: string;
  issuer: string;
  url: string;
  final_url: string;
  captured_at: string;
  name_sought: boolean;
  names_holder: boolean;
  /* On a nomination only: the name the nomination gives appears on the page.
     The student's own statement compared with the issuer's page - never a
     confirmation of the certificate. */
  names_student?: boolean;
  marked: boolean;
  /* qr_code, printed, given or built; empty on a picture kept by an older build. */
  address_source?: string;
  image_url: string;
  caption: string;
}

export interface DocumentVerification {
  document_id: string;
  tier: "issuer_confirmed" | "issuer_checkable" | "cross_document" | "attested_only";
  badge: string;
  issuer: string;
  identifier: string;
  outcome: "confirmed" | "answered" | "no_record" | "unreachable" | "not_attempted";
  link: IssuerLink | null;
  printed_link: string;
  printed_link_origin: "issuer_domain" | "unrecognised_domain" | "malformed" | "absent";
  identifier_confirmed: boolean;
  needs_attention: boolean;
  lines: string[];
  /* Absent from a reading saved by an older build, and null where no browser
     opened the issuer's page. */
  capture?: IssuerCapture | null;
  /* True where no issuer page was opened for this file and a badge or share link
     from the student could still be used. Decided on the server. */
  accepts_link?: boolean;
}

/* Which categories a document could support.
 *
 * A ranking, never a filter. A category absent from this list is one nothing in
 * the document pointed at - it is not one the student may not choose, and the UI
 * must never present it as such (design rules §2, rule 7). */
export interface SuggestionReason {
  evidence:
    | "document_type"
    | "extracted_field"
    | "research"
    | "student_record"
    | "approved_precedent"
    | "text_match"
    | "none";
  detail: string;
}

export interface CategorySuggestion {
  category: string;
  label: string;
  score: number;
  why: string;
  is_structural: boolean;
  reasons: SuggestionReason[];
}

export interface SuggestionSet {
  document_id: string;
  /* Which route answered. "rules" read the document's type; anything else
     compared its wording, which is weaker and is labelled as such on screen. */
  method: string;
  is_confident: boolean;
  notes: string[];
  suggestions: CategorySuggestion[];
}

/* Deep Document Intelligence: what one uploaded document is, what the credential
 * on it is worth, and the category the form opens in (src/research).
 *
 * Every fact carries where it came from, because they are not equally firm: a fee
 * read off the issuer's own pricing page and a line of reported practice are
 * different kinds of statement, and the panel labels each by its source. The pick
 * is a preselection - one click from any other category, never a decision. */
export type ResearchSource =
  | "document"
  | "ums_list"
  | "catalogue"
  | "researched"
  | "model"
  | "record"
  | "manual"
  | "practice";

export interface ResearchFact {
  label: string;
  value: string;
  source: ResearchSource;
  source_label: string;
  link: string;
}

export interface ResearchPick {
  category: string;
  label: string;
  grade_up_route: string;
  grade_up_level: string;
  seeks_full_course_equivalence: boolean | null;
  claimed_course_code: string;
  benefit: string;
  /* Reported practice, not in the Manual. Always shown with that label. */
  practice: string;
}

export interface ResearchFinding {
  document_id: string;
  headline: string;
  kind: string;
  kind_label: string;
  /* "researching" while a lookup runs on the server's own machine; the portal
     asks again until it is not. */
  status: "complete" | "researching" | "off" | "unavailable";
  facts: ResearchFact[];
  pick: ResearchPick | null;
  raises: string[];
  note: string;
  /* A certificate whose fee nothing knows yet: a receipt in the packet can set it.
     Absent from a finding served by an older build. */
  needs_fee?: boolean;
  /* How Grade Upgradation would read the document, whichever category ranks first. */
  grade_up?: { route: string; level: string };
}

export interface ResearchAgain {
  research: ResearchFinding;
  suggested_categories: SuggestionSet;
}

/* A title and description suggested from the uploaded documents. */
export interface ClaimDraft {
  title: string;
  description: string;
  /* "local_model", "template", or "none" when the documents named nothing. */
  source: string;
  note: string;
}

/* The course, issuer and date the issuer signed into this file's QR code, served
   only where that signature checked. Held so it can be handed back when a draft
   is asked for: Infosys Springboard's certificate prints no issuer name and no
   course code, so without these the drafter has nothing to name the achievement
   with and the student types the title under a confirmed certificate. */
export interface SignedRecord {
  issuer: string;
  course: string;
  issued_on: string;
}

export interface VisualAssets {
  candidate_photo?: string;
  candidate_signature?: string;
}

export interface CandidateDossier {
  identity?: {
    full_name?: string;
    dob?: string;
    gender?: string;
    category?: string;
    nationality?: string;
    parent_name?: string;
    parent_mobile?: string;
    mobile?: string;
    email?: string;
    address?: string;
  };
  academic?: {
    degree?: string;
    graduated_status?: string;
    graduation_year?: string;
    institution?: string;
  };
  examination?: {
    exam_title?: string;
    organizing_institute?: string;
    zonal_office?: string;
    paper?: string;
    exam_cities?: string[];
  };
  payment?: {
    payment_mode?: string;
    transaction_ref?: string;
    transaction_date?: string;
    fee_amount?: string;
    payment_for?: string;
  };
  security?: {
    digital_fingerprint?: string;
    e_signature?: string;
    zone_code?: string;
    enrollment_id?: string;
  };
  attributes?: Record<string, string>;
}

export interface ExtractionResult {
  /* The checklist requirements this file answers, decided by the server. */
  checklist_codes?: string[];
  visual_assets?: VisualAssets;
  dossier?: CandidateDossier;
  /* Set in the browser when the student uploaded this file against one row of
     the checklist, because no classifier can type what it is. Saved with the
     draft, so the reviewer sees which requirement the student said it answers. */
  attached_for?: string;
  /* On the "Another document" row only: what the student says the file is. */
  student_label?: string;
  document_id: string;
  source_label: string;
  route: string;
  document_type: string;
  fields: ExtractedField[];
  flags: Flag[];
  tokens_used: number;
  usable: boolean;
  verification: DocumentVerification;
  suggested_categories: SuggestionSet;
  /* Absent from a reading saved by an older build, and null when the research
     layer could not run - the ranking above still stands then. */
  research?: ResearchFinding | null;
  signed_record: SignedRecord | null;
  note: string;
}


/* What the student states about themselves, carried with their nomination.
   Supplied by them — this system never reads UMS — so every field is shown to a
   reviewer as stated, never as verified. Deliberately small: enough to tell whose
   nomination this is and to reach them about it, and no history of any kind. */
export interface Identity {
  full_name: string;
  registration_number: string;
  programme: string;
  school: string;
  email: string;
  phone: string;
  /* A small JPEG data URI from /api/photo, which re-encodes and so strips EXIF. */
  photo: string;
  is_supplied: boolean;
  display_name: string;
  missing: string[];
}

export interface VerifyPrompt {
  field: string;
  label: string;
  prompt: string;
}

export const EMPTY_IDENTITY: Identity = {
  full_name: "",
  registration_number: "",
  programme: "",
  school: "",
  email: "",
  phone: "",
  photo: "",
  is_supplied: false,
  display_name: "Not stated",
  missing: [],
};

/* A page held against a nomination while a decision is outstanding.
 *
 * `size` is there so a reviewer can tell a one-page certificate from a
 * forty-page merged packet before opening it. The bytes themselves never travel
 * in this listing. */
export interface EvidenceDocument {
  document_id: string;
  label: string;
  media_type: string;
  size: number;
  url: string;
  document_type?: string;
  fields?: ExtractedField[];
  visual_assets?: VisualAssets;
  dossier?: CandidateDossier;
}

export interface EvidenceList {
  nomination_id: string;
  documents: EvidenceDocument[];
  note: string;
}

/* ------------------------------------------------------------- discovery */

export type DiscoveredStatus = "candidate" | "needs_person" | "approved" | "rejected";

/* One sandbox run, with nothing that identifies the holder: whether the name was
 * read, whether the identifier was echoed, and where the page ended up. */
export interface DiscoveryRun {
  error: string;
  ended_on: string;
  on_portal_domain: boolean;
  names_holder: boolean;
  echoes_identifier: boolean;
  text_sha256: string;
}

export interface DiscoveredRecipeBody {
  kind: "url" | "form";
  portal_url: string;
  url_template: string;
  input_selector: string;
  name_selector: string;
  submit_selector: string;
  result_selector: string;
  rationale: string;
}

export interface DiscoveredRecipe {
  id: string;
  issuer_name: string;
  issuer_slug: string;
  source: string;
  portal_url: string;
  portal_domain: string;
  recipe: DiscoveredRecipeBody | null;
  synthesizer: string;
  control: DiscoveryRun | null;
  positive: DiscoveryRun | null;
  sandbox_success: boolean;
  status: DiscoveredStatus;
  notes: string[];
  created_at: string;
  reviewed_at: string | null;
  reviewed_by: string | null;
  review_reason: string;
}

export interface DiscoveryList {
  recipes: DiscoveredRecipe[];
  search_configured: boolean;
  note: string;
}

export interface DiscoveryRunInput {
  issuer_name: string;
  qr_url: string;
  certificate_id: string;
  candidate_name: string;
}

export interface DiscoveryRunResult {
  status: string;
  entry: "qr" | "search";
  notes: string[];
  recipe: DiscoveredRecipe | null;
}

/* ------------------------------------------------------ signing in, and people */

/* An account as the Internal Team sees it. Never carries a password, a code or
   their hashes. */
export interface Account {
  login_id: string;
  role: Role;
  role_label: string;
  subject_id: string;
  display_name: string;
  designation: string;
  department: string;
  category: string | null;
  category_label: string | null;
  is_active: boolean;
  is_demo: boolean;
  locked: boolean;
  locked_until: string | null;
  code_issued_at: string | null;
  /* A setup code is waiting to be used: a new staff account, or a reset. */
  code_outstanding: boolean;
  /* Whether the person has chosen a password yet, and when. */
  password_set: boolean;
  password_set_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AccountList {
  accounts: Account[];
  committee_designations: string[];
  categories: { value: string; label: string }[];
  note: string;
}

export interface AccountInput {
  role: Role;
  login_id: string;
  display_name: string;
  designation?: string;
  department?: string;
  category?: string | null;
}

/* A one-time setup code, shown once. */
export interface IssuedCode {
  account: Account;
  setup_code: string;
  note: string;
}

export interface AccountAudit {
  action: string;
  actor_role: string;
  actor_id: string;
  detail: string;
  at: string;
}

/* One refusal the server logged (src/workflow/security_log.py). `repeats` counts
   the same refusal from the same address within a minute, folded into one row. */
export interface SecurityEvent {
  event_id: number;
  at: string;
  kind: string;
  severity: "info" | "warning" | "critical";
  client: string;
  subject: string;
  detail: string;
  repeats: number;
}

export interface SecurityEvents {
  events: SecurityEvent[];
  summary: {
    hours: number;
    by_kind: { kind: string; severity: string; total: number; clients: number }[];
    busiest_clients: { client: string; total: number }[];
  };
  note: string;
}

/* ------------------------------------------------ Head of Department routing */

export interface DomainOption {
  key: string;
  label: string;
}

/* Where routing put a nomination (src/routing/assign.py, summary_for). A student
   gets `state` and `note` only; a reviewer gets the reason in full. */
export interface RoutingSummary {
  state: "pool" | "routing" | "assigned" | "waiting";
  note?: string;
  assigned_to?: string;
  kind?: "domain" | "admin" | "fallback" | "own" | "returning" | "forwarded" | "";
  forwarded_by_name?: string;
  domain?: string;
  domain_label?: string;
  matched?: string[];
  own_hod?: boolean;
  reason?: string;
  statement?: { statement_id: string; summary: string; english: string } | null;
  shared_courses?: string[];
  decided_at?: string;
}

/* Who a nomination may be sent on to (src/routing/assign.py, forward_options). */
export interface ForwardOption {
  subject_id: string;
  name: string;
  department: string;
  why: string;
  own_hod: boolean;
  open: number;
  capacity: number;
  full: boolean;
}

export interface ForwardOptions {
  domain_label: string;
  options: ForwardOption[];
  note: string;
}

/* What the system read from a Head of Department's benefit sentence. */
export interface StatementReading {
  english: string;
  courses: string[];
  achievements: string[];
  credentials: string[];
  benefit: string;
  benefit_label: string;
  domains: string[];
  keywords: string[];
  summary: string;
}

export interface HodStatement {
  statement_id: string;
  original: string;
  reading: StatementReading;
  added_at: string;
  added_by: string;
}

export interface HodCourse {
  code: string;
  name: string;
}

export interface HodProfile {
  subject_id: string;
  login_id: string;
  name: string;
  department: string;
  active: boolean;
  domains: DomainOption[];
  courses: HodCourse[];
  statements: HodStatement[];
  /* Open forms routed to them now, and the most they take before the next. */
  open: number;
  capacity: number;
  domain_catalogue: DomainOption[];
}

export interface RoutingOverview {
  capacity: number;
  domain_catalogue: DomainOption[];
  hods: (Omit<HodProfile, "capacity" | "domain_catalogue">)[];
  waiting: { domain: string; domain_label: string; since: string }[];
  pool: number;
  allocations: { student_login_id: string; hod_login_id: string; hod_name: string }[];
}

/* ------------------------------------------------------ reviewer: notes */

/* A reviewer's few words written out for the student, or their own words back
   with the reason the written version was not used. Nothing is sent by writing
   it: the reviewer still confirms the decision. */
export interface WrittenNote {
  original: string;
  message: string;
  changed: boolean;
  method: "assistant" | "kept";
  note: string;
  /* Which writer: this reviewer's own earlier message ("remembered"), their
     sentence with a new item in it ("your_shape"), a standard phrase, the grant
     itself for a note that only says how much of the course, or the model. Empty
     when their words were kept. */
  source: "remembered" | "your_shape" | "standard" | "grant" | "model" | "";
}

/* One message the writer keeps of how a reviewer writes. */
export interface NoteStyleLine {
  id: number;
  decision: string;
  typed: string;
  message: string;
  kept_at: string;
  reused_for_similar: boolean;
}

export interface NoteStyle {
  lines: NoteStyleLine[];
  limit: number;
}

/* ------------------------------------------------------ analytics */

export type Reach = "department" | "school";
export type Outcome = "accepted" | "rejected" | "returned" | "on_hold" | "in_review";

export interface AnalyticsViewer {
  role: Role;
  role_label: string;
  reach: Reach;
  name: string;
  designation: string;
  department: string;
  scope_label: string;
  /* Whether names may sit beside outcomes: the Head of School and the Coordinator. */
  sees_names: boolean;
}

export interface OutcomeCounts {
  accepted: number;
  rejected: number;
  returned: number;
  on_hold: number;
  in_review: number;
}

export interface Headline extends OutcomeCounts {
  school_registered: number;
  registered: number;
  applied: number;
  submitted: number;
  decided: number;
  acceptance_rate: number | null;
  median_days_to_decision: number | null;
  waiting_over_a_week: number;
  drafts: number;
  samples: number;
}

export interface BreakdownRow extends OutcomeCounts {
  submitted: number;
  acceptance_rate: number | null;
  median_days: number | null;
}

export interface CategoryRow extends BreakdownRow {
  category: string;
  label: string;
}

export interface DepartmentRow extends BreakdownRow {
  department: string;
  registered: number;
  applied: number;
}

export interface TimelineBucket {
  start: string;
  label: string;
  submitted: number;
  accepted: number;
  rejected: number;
  returned: number;
  held: number;
  resubmitted: number;
}

export interface Timeline {
  unit: "day" | "week" | "month";
  series: string[];
  buckets: TimelineBucket[];
}

export interface TurnaroundRow {
  stage: string;
  decisions: number;
  median_days: number | null;
  p90_days: number | null;
}

export interface Aging {
  open: number;
  bands: { band: string; count: number }[];
  where: { where: string; count: number }[];
  on_hold: number;
  hold_ended: number;
}

export interface RankedRow extends OutcomeCounts {
  name: string;
  submitted: number;
  acceptance_rate: number | null;
}

export interface AcceptedCategory {
  category: string;
  label: string;
  submitted: number;
  accepted: number;
  issuers: RankedRow[];
  kinds: RankedRow[];
}

export interface Theme {
  label: string;
  count: number;
  rejected: number;
  returned: number;
  examples: string[];
}

export interface ReasonsView {
  rejected: number;
  returned: number;
  on_hold: number;
  themes: Theme[];
  /* The words of the word cloud: counted once per reason, shown when two or more
     reasons used them, names taken out first. Absent from an older build. */
  words?: { word: string; count: number }[];
  by_category: { label: string; count: number; themes: Theme[] }[];
  rejected_at: { desk: string; count: number }[];
  resubmitted_then_accepted: number;
}

export interface Applicant {
  name: string;
  registration_number: string;
  programme: string;
  submitted: number;
  categories: number;
  /* Present only for the Head of School and the Coordinator. */
  department?: string;
  accepted?: number;
  rejected?: number;
  returned?: number;
  on_hold?: number;
  in_review?: number;
}

export interface StaffRow {
  name: string;
  desk: string;
  department: string;
  open_now: number;
  oldest_open_days: number | null;
  passed_on: number;
  accepted: number;
  returned: number;
  rejected: number;
  held: number;
  decided: number;
  median_days: number | null;
  capacity: number | null;
}

export interface OwnDesk {
  open_now?: number;
  oldest_open_days?: number | null;
  passed_on?: number;
  returned?: number;
  rejected?: number;
  median_days?: number | null;
}

export interface CheckShare {
  documents: number;
  confirmed_by_issuer: number;
  confirmed_share: number | null;
  nominations_fully_confirmed: number;
  documents_used_before: number;
}

export interface AttentionRow {
  category: string;
  where_now: string;
  days_waiting: number;
  student?: string;
  registration_number?: string;
  title?: string;
  desk?: string;
}

export interface Attention {
  holds_past_deadline: number;
  over_a_week: number;
  waiting_for_a_head: number;
  oldest: AttentionRow[];
  full_desks: { name: string; open_now: number; capacity: number }[];
}

export interface ReportKindInfo {
  key: string;
  title: string;
  description: string;
}

export interface Summary {
  text: string;
  points: string[];
  advice: string[];
  method: "assistant" | "rules";
  based_on: number;
  dropped: number;
  note: string;
}

export interface AnalyticsOptions {
  periods: { key: string; label: string }[];
  categories: { value: string; label: string }[];
  outcomes: { value: Outcome; label: string }[];
  departments: string[];
}

export interface AnalyticsOverview {
  viewer: AnalyticsViewer;
  filters: string;
  generated_at: string;
  departments: string[];
  headline: Headline;
  funnel: { step: string; students: number }[];
  by_category: CategoryRow[];
  by_department: DepartmentRow[];
  timeline: Timeline;
  turnaround: TurnaroundRow[];
  aging: Aging;
  accepted_most: { overall_issuers: RankedRow[]; categories: AcceptedCategory[] };
  reasons: ReasonsView;
  applicants: Applicant[];
  staff: StaffRow[];
  own_desk: OwnDesk;
  courses: { course: string; submitted: number; accepted: number }[];
  checks: CheckShare;
  attention: Attention;
  reports: ReportKindInfo[];
  options: AnalyticsOptions;
  summary: Summary | null;
  assistant_on: boolean;
}

export interface AnalyticsFilters {
  period: string;
  from?: string;
  to?: string;
  categories: string[];
  departments: string[];
  outcomes: Outcome[];
}

export interface StudentRow extends OutcomeCounts {
  registration_number: string;
  name: string;
  programme: string;
  department: string;
  allocated_hod: string;
  registered: boolean;
  submitted: number;
  categories: string[];
  last_activity: string | null;
}

export interface StudentRecord {
  registration_number: string;
  name: string;
  programme: string;
  department: string;
  allocated_hod: string;
  registered: boolean;
  nominations: {
    title: string;
    category: string;
    outcome: string;
    where_now: string;
    submitted_at: string | null;
    decided_at: string | null;
    reason: string;
    documents: { kind: string; issuer: string }[];
  }[];
}

export interface AssistantAnswer {
  text: string;
  understood: string;
  method: "assistant" | "keywords";
  notes: string[];
  table: { title: string; columns: string[]; rows: string[][]; total: number } | null;
  file: { token: string; filename: string; rows: number } | null;
  summary: Summary | null;
}
