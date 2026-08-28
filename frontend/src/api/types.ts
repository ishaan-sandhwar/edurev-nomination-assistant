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

export interface PrepareResponse {
  claimed_category: string;
  eligibility: EligibilityRow[];
  packet: Packet;
  review: Review;
  mapping: Mapping | null;
  /* Added by the student portal when it saves, not by /api/prepare: what was read
     out of each attached document, so a reviewer sees the values and the issuer
     link beside the page itself. */
  evidence?: ExtractionResult[];
  verification_points?: CheckPoint[];
  disclaimer: string;
}

export interface CategoryOption {
  value: string;
  label: string;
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
}

export interface PrepareRequest {
  profile: ProfileIn;
  achievement: AchievementIn;
  supplied_document_codes: string[];
  include_mapping?: boolean;
  mapping_top_k?: number;
}


/* ------------------------------------------------------------------ portals */

export type Role = "student" | "committee" | "hod" | "admin";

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

export type Stage = "draft" | "committee_review" | "hod_review" | "accepted" | "returned";

export type WorkflowAction = "submit" | "approve" | "return" | "reopen";

export interface SessionResponse {
  token: string;
  role: Role;
  role_label: string;
  subject_id: string;
  /* A worked example for this handle, held in the repository as a fixture. Not a
     University record: nothing in this system reads one. */
  example_identity?: Identity;
  note: string;
}

/* One thing a reviewer confirms, and the source they confirm it against. Short
   by design: this is read in a column beside the evidence, not in prose. */
export interface CheckPoint {
  code: string;
  label: string;
  against: string;
  value: string;
}

/* Who ticked a point and when. Carried so the Head of School reads what the
   Standing Committee already confirmed rather than confirming it again. */
export interface CheckRecord {
  role: string;
  role_label: string;
  by: string;
  at: string;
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
}

export interface HistoryEntry {
  actor_role: Role;
  actor_label: string;
  action: WorkflowAction;
  from_stage: string;
  to_stage: string;
  reason: string;
  at: string;
  line: string;
}

export interface NominationDetail extends NominationSummary {
  payload: PrepareResponse | Record<string, never>;
  verify_in_ums: VerifyPrompt[];
  /* The reviewer's worklist for this nomination, and what has been ticked on it. */
  verification_points: CheckPoint[];
  checks: Record<string, CheckRecord>;
  history: HistoryEntry[];
}

export interface NominationList {
  role: Role;
  nominations: NominationSummary[];
  queue_note: string;
}

export interface ExtractedField {
  name: string;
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
}

export interface DocumentVerification {
  document_id: string;
  tier: "issuer_confirmed" | "issuer_checkable" | "cross_document" | "attested_only";
  badge: string;
  issuer: string;
  identifier: string;
  outcome: "confirmed" | "no_record" | "unreachable" | "not_attempted";
  link: IssuerLink | null;
  printed_link: string;
  printed_link_origin: "issuer_domain" | "unrecognised_domain" | "malformed" | "absent";
  identifier_confirmed: boolean;
  needs_attention: boolean;
  lines: string[];
}

/* Which categories a document could support.
 *
 * A ranking, never a filter. A category absent from this list is one nothing in
 * the document pointed at - it is not one the student may not choose, and the UI
 * must never present it as such (design rules §2, rule 7). */
export interface SuggestionReason {
  evidence: "document_type" | "extracted_field" | "text_match" | "none";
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

export interface ExtractionResult {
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
}

export interface EvidenceList {
  nomination_id: string;
  documents: EvidenceDocument[];
  note: string;
}
