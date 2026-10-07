/* What people read in place of the system's own names for things.
 *
 * The server names a field "verification_id", a document "mooc_certificate" and a
 * file by its content hash ("71a0c74fde2b.pdf"). Those names are right for the
 * code and meaningless on the page, and the portal will sit inside UMS, in front
 * of students and staff who never see the code. Every screen asks here instead.
 */

import { OTHER_DOCUMENT, OTHER_DOCUMENT_LABEL } from "./extraDocument";

const FIELD_LABELS: Record<string, string> = {
  document_type: "Document",
  holder_name: "Name",
  organization: "Issued by",
  organization_tier: "Kind of issuer",
  role: "Title",
  start_date: "From",
  end_date: "To",
  duration_months: "Duration",
  stipend_amount_inr: "Stipend",
  issuing_authority: "Issuing authority",
  verification_id: "Certificate ID",
};

const DOCUMENT_TYPE_LABELS: Record<string, string> = {
  mooc_certificate: "Certificate",
  score_card: "Score card",
  internship_offer_letter: "Internship offer letter",
  internship_completion: "Internship completion certificate",
  bank_statement: "Bank statement",
  income_tax_return: "Income tax return",
  ngo_certificate: "NGO certificate",
  undertaking: "Undertaking form",
  admit_card: "Admit card",
  application_form: "Exam application form",
  publication: "Research publication",
  patent: "Patent document",
  geotagged_photo: "Geo-tagged photograph",
  payment_receipt: "Payment receipt",
  unrecognised: "Document",
};

const CATEGORY_LABELS: Record<string, string> = {
  revenue_generation: "Revenue Generation",
  internship_beyond_curriculum: "Internship Beyond Curriculum",
  nptel_mooc: "NPTEL / Proctored MOOC",
  projects: "Projects",
  recognition_of_prior_learning: "Recognition of Prior Learning",
  grade_upgradation: "Grade Upgradation",
  community_service: "Community Service",
  attendance_benefit_10_percent: "10% Attendance Benefit",
  duty_leave: "Duty Leave",
  semester_abroad: "Semester Abroad",
  pending_social_media_presence: "Social Media Presence",
  pending_co_curricular: "Co-curricular / Extra-curricular",
  pending_earn_extra_credits: "Earn Extra Credits",
};

const VALUE_LABELS: Record<string, string> = {
  industry_certification: "Industry certification",
  national_programme: "National programme",
};

/* How a file was read. Honest about the one route that leaves the portal. */
export const ROUTE_LABELS: Record<string, string> = {
  cache: "Read here, not sent anywhere",
  registry: "Read here, not sent anywhere",
  text_layer: "Read here, not sent anywhere",
  ocr: "Read here from a scan, not sent anywhere",
  vision_model: "Read with an outside reading service",
  failed: "Could not be read - a person will read it",
};

/* "some_word" as "Some word", for a name nothing above covers. */
function spoken(raw: string): string {
  const words = raw.replace(/_/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : words;
}

export function spokenCategory(category: string): string {
  return CATEGORY_LABELS[category] ?? spoken(category);
}

export function fieldLabel(name: string): string {
  return FIELD_LABELS[name] ?? spoken(name);
}

export function documentTypeLabel(type: string | undefined | null): string {
  return (type && DOCUMENT_TYPE_LABELS[type]) || "Document";
}

/* A read value as a person should see it: a document type or an issuer kind in
   words, anything else as it was printed. */
export function fieldValue(name: string, value: unknown): string {
  const text = value === null || value === undefined ? "" : String(value);
  if (name === "document_type") return documentTypeLabel(text);
  return VALUE_LABELS[text] ?? text;
}

/* A stored file's name - the content hash the server files it under - as the kind
   of document it is, found among the readings that carry the same name. */
export function fileName(
  label: string,
  readings?: {
    source_label: string;
    document_type?: string | null;
    attached_for?: string | null;
  }[],
): string {
  const reading = readings?.find((item) => item.source_label === label);
  /* The student's extra page says so in its name, not only once it is opened. */
  if (reading?.attached_for === OTHER_DOCUMENT) return OTHER_DOCUMENT_LABEL;
  if (reading) return documentTypeLabel(reading.document_type);
  return /^[0-9a-f]{8,}\.[a-z0-9]+$/i.test(label) ? "Uploaded document" : label;
}

/* Where in the portal an address points, as a person would say it. */
const PLACES: [RegExp, string][] = [
  [/^\/api\/(session|login)\b/, "signing in"],
  [/^\/api\/accounts\b/, "accounts"],
  [/^\/api\/nominations\/[^/\s]+\/evidence/, "a nomination's documents"],
  [/^\/api\/nominations\/[^/\s]+/, "one nomination"],
  [/^\/api\/nominations\b/, "the nominations list"],
  [/^\/api\/admin\/security-events/, "the security log"],
  [/^\/api\/admin\/routing/, "Head of Department routing"],
  [/^\/api\/admin\b/, "the Internal Team's pages"],
  [/^\/api\/analytics\b/, "analytics"],
  [/^\/api\/(extract|photo)\b/, "reading an upload"],
  [/^\/api\/review\b/, "a reviewer's tools"],
];

function place(path: string): string {
  return PLACES.find(([pattern]) => pattern.test(path))?.[1] ?? "another page";
}

/* A security line as the Internal Team reads it: "GET /api/admin/routing" says
   "Head of Department routing", and a stale token says what it is. */
export function plainDetail(detail: string): string {
  return detail
    .replace(/a token that opens no session/g, "a sign-in that has ended")
    .replace(/\b(?:GET|POST|PUT|PATCH|DELETE)\s+(\/api\/\S*)/g, (_, path: string) => place(path))
    .replace(/\/api\/\S*/g, (path) => place(path));
}

/* A file's name on the page: the checklist row it was uploaded on, else what kind
   of document it is - never the content hash the server files it under. */
export function fileLabel(
  item: { document_type?: string | null; attached_for?: string | null },
  rowLabels?: Record<string, string>,
): string {
  const row = item.attached_for && rowLabels?.[item.attached_for];
  return row || documentTypeLabel(item.document_type);
}
