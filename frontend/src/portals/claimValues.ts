/* Values the rules need, read off the files a student uploaded.
 *
 * Kept apart from the form that shows them so that component file exports only
 * components, which is what React fast refresh needs to keep a half-filled claim
 * in place while the code under it changes.
 */

import type { AchievementIn, ExtractionResult } from "../api/types";

export type NumberKey =
  | "stipend_amount_inr"
  | "duration_months"
  | "revenue_amount_inr"
  | "community_service_hours"
  | "duty_leave_days_requested";

export type AnswerKey =
  | "is_family_business_income"
  | "end_term_exam_appeared"
  | "organization_has_80g_registration"
  | "has_geotagged_evidence"
  | "is_competitive_exam";

/* A value taken off an uploaded file, and which row that file was uploaded on. */
export interface ReadValue {
  value: number | boolean;
  row: string;
  documentType: string;
}

export type ReadValues = Partial<Record<NumberKey | AnswerKey, ReadValue>>;

/* An exam's own documents. One of these uploaded answers "For a competitive
   exam?": the claim is for that exam. It was asked of a student who had just
   uploaded GATE's application form (26 September 2026). Still editable, and shown
   as read from that file, like every value here. */
const EXAM_DOCUMENTS = new Set(["admit_card", "application_form", "score_card"]);

function number(raw: string | null): number | null {
  if (!raw) return null;
  const cleaned = raw.replace(/[^\d.]/g, "");
  const value = Number.parseFloat(cleaned);
  return Number.isFinite(value) ? value : null;
}

/* Every value the uploaded files settle, first file first. */
export function readClaimValues(evidence: ExtractionResult[]): ReadValues {
  const read: ReadValues = {};
  for (const item of evidence) {
    const row = item.attached_for ?? (item.checklist_codes ?? [])[0] ?? "";
    const origin = { row, documentType: item.document_type };
    for (const [field, key] of [
      ["stipend_amount_inr", "stipend_amount_inr"],
      ["duration_months", "duration_months"],
    ] as const) {
      const value = number(item.fields.find((entry) => entry.name === field)?.value ?? null);
      if (value !== null && read[key] === undefined) read[key] = { value, ...origin };
    }
    const answers = new Set([item.attached_for, ...(item.checklist_codes ?? [])]);
    if (answers.has("GEOTAGGED_PHOTOS") && read.has_geotagged_evidence === undefined) {
      read.has_geotagged_evidence = { value: true, ...origin };
    }
    if (answers.has("ORG_80G_CERTIFICATE") && read.organization_has_80g_registration === undefined) {
      read.organization_has_80g_registration = { value: true, ...origin };
    }
    if (EXAM_DOCUMENTS.has(item.document_type) && read.is_competitive_exam === undefined) {
      read.is_competitive_exam = { value: true, ...origin };
    }
  }
  return read;
}

/* The claim with read values filled in wherever the student has not answered. */
export function withReadValues(achievement: AchievementIn, read: ReadValues): AchievementIn {
  let next = achievement;
  for (const [key, entry] of Object.entries(read) as [keyof ReadValues, ReadValue][]) {
    if (achievement[key] === undefined) next = { ...next, [key]: entry.value };
  }
  return next;
}

