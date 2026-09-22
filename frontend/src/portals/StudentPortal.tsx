/* The student portal: prepare a nomination, attach what it needs, submit it.
 *
 * The interesting part is Recognition of Prior Learning. Everywhere else the
 * question is "which documents do you have"; in RPL it often is not, because some
 * exemptions are decided on the academic record alone — a CGPA, or a CGPA and the
 * marks in named subjects. Demanding an upload there would invent a requirement
 * the University does not impose, so the form asks first whether the claim rests
 * on the record, and the checklist answers with nothing to upload when it does.
 *
 * Two honesty rules hold throughout:
 *
 * * A value the student states about their own record is labelled as stated, and
 *   as something the Standing Committee will confirm in UMS. This system never
 *   reads UMS (design rules §2, rule 4), so it must never imply it verified one.
 * * A condition that cannot be met yet — the RPL examination, sat after
 *   acceptance — is shown as pending, never as a gap. A student should not see a
 *   red mark for something nobody could have supplied.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  actOnNomination,
  attachEvidence,
  createNomination,
  draftClaim,
  extractDocument,
  fetchCategories,
  fetchCourses,
  listNominations,
  fetchGradeUpRoutes,
  needsReuseNote,
  prepare,
  readNomination,
} from "../api/client";
import type { NeedsDeclaration } from "../api/client";
import type {
  AchievementIn,
  CategoryOption,
  CourseOption,
  ExtractionResult,
  GradeUpRoute,
  Identity,
  NominationDetail,
  NominationSummary,
  PrepareResponse,
  ProfileIn,
} from "../api/types";
import { EMPTY_IDENTITY } from "../api/types";
import { Tally } from "../components/Ledger";
import { NameCheck } from "../components/NameCheck";
import { CourseMapping, DocumentPacket, RecordEvidence } from "../components/Panels";
import type { RowAttachment } from "../components/Panels";
import { NoteField } from "../components/StudentNote";
import { PriorClaims } from "../components/PriorClaims";
import { ProfileForm } from "../components/ProfileForm";
import { changed, useLatest, usePoll } from "../usePoll";
import { ClaimDetails } from "./ClaimDetails";
import { readClaimValues, withReadValues } from "./claimValues";
import { Evidence } from "./Evidence";
import { History, StageBadge, whenMoment } from "./Shared";
import { JourneyStepper } from "../components/JourneyStepper";
import { EvidenceViewer } from "../components/EvidenceViewer";
import { CategoryGrid } from "../components/CategoryGrid";
import { StudentStartHub } from "../components/StudentStartHub";

const RPL = "recognition_of_prior_learning";
const GRADE_UP = "grade_upgradation";
const OTHER_COURSE = "__other__";

const DEBOUNCE_MS = 220;

/* The form opens on the Student Start Hub with no category pre-selected.
   Pre-selecting NPTEL confused students who were claiming other categories
   (like GATE attendance benefits, research papers, patents, or hackathons).
   Now the student starts cleanly: by dropping their document or choosing their category. */
const INITIAL_PROFILE: ProfileIn = {};

const INITIAL_ACHIEVEMENT: AchievementIn = {
  category: "",
  title: "",
  description: "",
  seeks_full_course_equivalence: true,
};

interface DetectedGradeUp {
  route: string;
  routeLabel: string;
  level: string;
  sourceLabel: string;
}

function detectGradeUpAchievement(evidence: ExtractionResult[]): DetectedGradeUp | null {
  if (!evidence || evidence.length === 0) return null;

  // Check most recently uploaded evidence first
  for (const item of [...evidence].reverse()) {
    const textBlob = (
      item.document_type +
      " " +
      (item.source_label ?? "") +
      " " +
      item.fields.map((f) => `${f.name}:${f.value}`).join(" ")
    ).toLowerCase();

    // 1. Proctored & Industry Certifications (Oracle, Coursera, NPTEL, AWS, Azure, GCP, Cisco)
    if (
      item.document_type === "mooc_certificate" ||
      /certificate|certification|credential|oracle|coursera|aws|azure|cisco|nptel|swayam|udemy|edx/.test(textBlob)
    ) {
      if (/nptel|swayam|proctored/.test(textBlob)) {
        return {
          route: "proctored_certification",
          routeLabel: "Proctored certification",
          // The grade in the mapped course is the student's to state; no certificate prints it.
          level: "",
          sourceLabel: item.source_label || "Proctored Certificate",
        };
      }
      // International or national is the school's reading of the certificate, not
      // something printed on it, so the level stays a choice (decided 14 Sep 2026).
      return {
        route: "certification",
        routeLabel: "Certification",
        level: "",
        sourceLabel: item.source_label || "Certificate",
      };
    }

    // 2. Recruitment examination (GATE, CAT, UPSC, National Exams, Admit Cards, Score Cards)
    if (
      item.document_type === "admit_card" ||
      item.document_type === "application_form" ||
      item.document_type === "score_card" ||
      /\bgate\b|\bcat\b|\bupsc\b|\bgre\b|\bgmat\b|\bnda\b|\bcds\b|recruitment\s+exam|examination\s+form|application\s+form|hall\s+ticket/.test(textBlob)
    ) {
      return {
        route: "recruitment_exam",
        routeLabel: "Recruitment examination",
        // An admit card or application form does not show that the exam was qualified.
        level: "",
        sourceLabel: item.source_label || "Admit Card / Exam Form",
      };
    }

    // 3. Research publication (Scopus / IEEE / Springer / Journals)
    if (
      item.document_type === "publication" ||
      /scopus|ieee|springer|elsevier|nature|arxiv|doi|issn|isbn|journal|conference proceeding/.test(textBlob)
    ) {
      // Only a quartile the document states; a paper rarely prints its own.
      let level = "";
      if (/\bq1\b|quartile 1/.test(textBlob)) level = "Q1";
      else if (/\bq2\b|quartile 2/.test(textBlob)) level = "Q2";
      return {
        route: "research_publication",
        routeLabel: "Research publication (Scopus)",
        level,
        sourceLabel: item.source_label || "Publication Record",
      };
    }

    // 4. Patent
    if (
      item.document_type === "patent" ||
      /patent|ipindia|wipo|inventor|patent application/.test(textBlob)
    ) {
      let level = "";
      if (/granted|certificate of grant/.test(textBlob)) level = "Granted";
      else if (/published|publication date/.test(textBlob)) level = "Published";
      else if (/\bfiled\b|date of filing|application no/.test(textBlob)) level = "Filed";
      return {
        route: "patent",
        routeLabel: "Patent",
        level,
        sourceLabel: item.source_label || "Patent Document",
      };
    }

    // 5. Technical competition / Hackathon
    if (/hackathon|coding competition|codechef|leetcode|icpc|smart india hackathon|sih|ideathon|datathon|robotics/.test(textBlob)) {
      // The tier follows the organiser (IIT, NIT, college) and the position may not
      // be printed at all; neither is guessed, so the student picks the level.
      return {
        route: "hackathon",
        routeLabel: "Technical competition / Hackathon",
        level: "",
        sourceLabel: item.source_label || "Hackathon Certificate",
      };
    }

    // 6. Full-term paid internship or placement
    if (
      item.document_type === "internship_completion" ||
      item.document_type === "internship_offer_letter" ||
      /internship|trainee|stipend/.test(textBlob)
    ) {
      return {
        route: "full_term_internship",
        routeLabel: "Full-term paid internship or placement",
        level:
          item.document_type === "internship_completion" || /completed|completion/.test(textBlob)
            ? "Completed"
            : "",
        sourceLabel: item.source_label || "Internship Letter",
      };
    }

    // 7. Copyright / Design
    if (/copyright|design registration|industrial design/.test(textBlob)) {
      return {
        route: "copyright_design",
        routeLabel: "Copyright / Design",
        level: /published|registered|registration/.test(textBlob) ? "Published" : "",
        sourceLabel: item.source_label || "Copyright Certificate",
      };
    }

    // 8. Industry Grade Assessment
    if (/amcat|cocube|cocubes|mercer|mettl|tcs nqt|assessment score/.test(textBlob)) {
      return {
        route: "industry_assessment",
        routeLabel: "Industry grade assessment",
        level: "AMCAT, COCUBE or MERCER METTL",
        sourceLabel: item.source_label || "Assessment Scorecard",
      };
    }
  }

  return null;
}

/* The category a dropped document opens in. The server has already ranked the
   categories for this document, and it knows things this file does not - that a
   plain course completion ranks Recognition of Prior Learning above Grade
   Upgradation, for one (docs/data_gaps.md §5a). Its first suggestion wins; the
   pattern match below is only for a reading that came back with none. */
function startingCategory(read: ExtractionResult): string {
  return read.suggested_categories?.suggestions?.[0]?.category || detectCategoryFromEvidence(read);
}

export function detectCategoryFromEvidence(item: ExtractionResult): string {
  const textBlob = (
    item.document_type +
    " " +
    (item.source_label ?? "") +
    " " +
    item.fields.map((f) => `${f.name}:${f.value}`).join(" ")
  ).toLowerCase();

  // 1. Research publication or Patent -> Grade Upgradation
  if (
    item.document_type === "publication" ||
    item.document_type === "patent" ||
    /scopus|ieee|springer|elsevier|doi|issn|isbn|journal|patent|ipindia|wipo/.test(textBlob)
  ) {
    return "grade_upgradation";
  }

  // 2. Professional Certification or Proctored Certification -> Grade Upgradation or NPTEL
  if (
    item.document_type === "mooc_certificate" ||
    /oracle|coursera|aws|azure|cisco|credential|certificate|certification|proctored/.test(textBlob)
  ) {
    if (/nptel|swayam|credit transfer|course equivalence/.test(textBlob)) {
      return "nptel_mooc";
    }
    return "grade_upgradation";
  }

  // 3. GATE, CAT, UPSC, Admit Card, Exam Application Form -> 10% Attendance Benefit
  if (
    item.document_type === "admit_card" ||
    item.document_type === "application_form" ||
    /\bgate\b|\bcat\b|\bupsc\b|\bgre\b|\bgmat\b|\bnda\b|\bcds\b|recruitment|examination form|application form|hall ticket/.test(textBlob)
  ) {
    return "attendance_benefit_10_percent";
  }

  // 4. Hackathon / Coding Competition
  if (/hackathon|coding competition|codechef|leetcode|icpc|smart india hackathon|sih/.test(textBlob)) {
    return "grade_upgradation";
  }

  // 5. Internship completion or offer letter
  if (
    item.document_type === "internship_completion" ||
    item.document_type === "internship_offer_letter" ||
    /internship|stipend|trainee/.test(textBlob)
  ) {
    return "internship_beyond_curriculum";
  }

  // 6. Community service / NGO
  if (
    item.document_type === "ngo_certificate" ||
    /ngo|community service|volunteering|social service|80g/.test(textBlob)
  ) {
    return "community_service";
  }

  // 7. Revenue Generation / Invoices / Freelancing
  if (
    item.document_type === "bank_statement" ||
    item.document_type === "income_tax_return" ||
    /freelance|invoice|commercial income|upwork|fiverr|gstin/.test(textBlob)
  ) {
    return "revenue_generation";
  }

  return "grade_upgradation";
}

type Tab = "prepare" | "mine";

export function StudentPortal({
  subjectId,
  example,
  standing,
}: {
  subjectId: string;
  /* The server's worked example for this handle. Seeds the form so a
     demonstration does not open on somebody typing their own name; every field
     stays editable, because in production the student is still the source. */
  example?: Identity;
  /* The standing held against the same handle. Same seam, same caveat: stated,
     never verified, and the reviewer confirms it in UMS regardless. */
  standing?: ProfileIn;
}) {
  const [tab, setTab] = useState<Tab>("prepare");
  const [profile, setProfile] = useState<ProfileIn>(standing ?? INITIAL_PROFILE);
  const [achievement, setAchievement] = useState<AchievementIn>(INITIAL_ACHIEVEMENT);
  /* The English the committee will read, and whether the student has said it
     is right. Deliberately not part of `achievement`: that object is the body
     of /api/prepare, which forbids fields it does not know. */
  const [noteEnglish, setNoteEnglish] = useState("");
  const [noteClaims, setNoteClaims] = useState<string[]>([]);
  const [noteConfirmed, setNoteConfirmed] = useState(false);
  const [categories, setCategories] = useState<CategoryOption[]>([]);
  const [courses, setCourses] = useState<CourseOption[]>([]);
  const [result, setResult] = useState<PrepareResponse | null>(null);
  const [evidence, setEvidence] = useState<ExtractionResult[]>([]);
  /* Title and description are drafted from the documents, on this machine,
     until the student writes their own. A field they have typed in is never
     overwritten; emptying it hands it back to the draft. */
  const [titleEdited, setTitleEdited] = useState(false);
  const [descriptionEdited, setDescriptionEdited] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [draftNote, setDraftNote] = useState("");
  /* The files themselves, held between reading them and saving the draft.
     Reading happens first and fills the form in; only saving produces a
     nomination id to hold the bytes against. Without this the reviewer opens the
     nomination and finds no pages, which is the one thing this portal exists to
     put in front of them. */
  /* Keyed by the reading's `document_id` (a content hash), so a file removed
     from a checklist row takes its bytes with it rather than being uploaded
     with the draft anyway. */
  const [files, setFiles] = useState<{ id: string; file: File }[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [mine, setMine] = useState<NominationSummary[]>([]);
  const [open, setOpen] = useState<NominationDetail | null>(null);
  /* Set when a submission was stopped because a document in the packet already
     backs an accepted nomination. Holds what the server said and which
     nomination it was about, so the declaration is written and retried in place
     rather than the student being sent back to the start. */
  const [reuseAsk, setReuseAsk] = useState<
    ({ id: string } & NeedsDeclaration) | null
  >(null);
  /* Carried across nominations within a session: a student filling their second
     one should not retype their own name and registration number. */
  const [identity, setIdentity] = useState<Identity>(example ?? EMPTY_IDENTITY);
  const [isCatModalOpen, setIsCatModalOpen] = useState(false);
  const [isStartingUpload, setIsStartingUpload] = useState(false);

  const inFlight = useRef<AbortController | null>(null);
  const isRpl = achievement.category === RPL;
  const isGradeUp = achievement.category === GRADE_UP;

  useEffect(() => {
    const controller = new AbortController();
    fetchCategories(controller.signal)
      .then((body) => setCategories([...body.documented, ...(body.criteria_pending ?? [])]))
      .catch(() => undefined);
    /* Failure is silent on purpose: with no list the course field falls back to
       a text box, which is exactly what it was before. A student is never
       blocked because a convenience did not load. */
    fetchCourses(controller.signal)
      .then((body) => setCourses(body.courses))
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  /* `open` is read inside the poll but must not restart it, or the interval is
     torn down and recreated on every change to the panel. A ref keeps the poll
     callback stable while still seeing the current value. */
  const openRef = useLatest(open);

  const refreshMine = useCallback(async () => {
    try {
      const fresh = (await listNominations()).nominations;
      setMine((prior) =>
        changed(prior, fresh, (item) => `${item.id}:${item.stage}:${item.updated_at}`)
          ? fresh
          : prior,
      );

      // Seed the form from the most recent nomination that carries an identity,
      // so returning to the portal does not mean typing it all again.
      const carried = fresh.find((item) => item.identity?.is_supplied);
      if (carried) setIdentity((prior) => (prior.is_supplied ? prior : carried.identity));

      // The panel beside the list shows the same nomination. If it moved, that
      // panel is now wrong, and a student watching it would see the badge in the
      // list change while the detail next to it did not.
      const showing = openRef.current;
      if (showing) {
        const summary = fresh.find((item) => item.id === showing.id);
        if (summary && summary.updated_at !== showing.updated_at) {
          setOpen(await readNomination(showing.id));
        }
      }
    } catch (cause) {
      if (cause instanceof ApiError) setError(cause.message);
    }
  }, [openRef]);

  /* Polled so a decision arriving from a reviewer appears on the student's screen
     while they are looking at it, rather than on their next reload. */
  usePoll(refreshMine);

  /* Checklist requirements the uploaded files answer. The mapping from a reading
     to a requirement lives on the server and travels with the reading. A file
     uploaded on a row answers that row only: it counts as read when its reading
     agrees, and as the student's assignment (`statedCodes`) when the reading
     cannot confirm it - never as a second requirement it happened to resemble. */
  const suppliedCodes = useMemo(
    () =>
      Array.from(
        new Set(
          evidence.flatMap((item) => {
            const codes = item.checklist_codes ?? [];
            if (!item.attached_for) return codes;
            return codes.includes(item.attached_for) ? [item.attached_for] : [];
          }),
        ),
      ),
    [evidence],
  );

  const statedCodes = useMemo(
    () =>
      Array.from(
        new Set(
          evidence.flatMap((item) =>
            item.attached_for && !(item.checklist_codes ?? []).includes(item.attached_for)
              ? [item.attached_for]
              : [],
          ),
        ),
      ),
    [evidence],
  );

  const draftInputs = useLatest({
    evidence,
    category: achievement.category,
    titleEdited,
    descriptionEdited,
  });
  const readingsKey = evidence.map((item) => item.document_id).join("|");

  useEffect(() => {
    const latest = draftInputs.current;
    if (!readingsKey || (latest.titleEdited && latest.descriptionEdited)) return;
    const controller = new AbortController();
    /* Waits for a burst of uploads to settle, so three files dropped together
       ask the model once rather than three times. */
    const timer = window.setTimeout(() => {
      setDrafting(true);
      draftClaim(
        {
          category: latest.category,
          readings: latest.evidence.slice(0, 12).map((item) => ({
            document_type: item.document_type,
            fields: item.fields
              .filter((field) => field.value)
              .slice(0, 20)
              .map((field) => ({ name: field.name, value: String(field.value).slice(0, 300) })),
            /* Sent back as the server served it. A certificate can print a name and
               nothing else while its QR code carries the course, the issuer and the
               date under the issuer's signature; without this the drafter sees the
               empty page rather than the signed record. */
            ...(item.signed_record ? { signed: item.signed_record } : {}),
          })),
        },
        controller.signal,
      )
        .then((draft) => {
          if (draft.source === "none") return;
          const now = draftInputs.current;
          setAchievement((prior) => ({
            ...prior,
            title: now.titleEdited ? prior.title : draft.title,
            description: now.descriptionEdited ? prior.description : draft.description,
          }));
          setDraftNote(draft.note);
        })
        .catch(() => undefined)
        .finally(() => {
          if (!controller.signal.aborted) setDrafting(false);
        });
    }, 600);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
      setDrafting(false);
    };
    /* The category is a dependency, not only an input: choosing a suggested
       category keeps the documents, and a title drafted for the old category
       ("Grade Upgradation in …") stayed on an RPL claim until it re-ran here. */
  }, [readingsKey, achievement.category, draftInputs]);

  /* Intelligent Auto-Detection of Achievement Type & Merit Level from Document Evidence */
  const detectedAchievement = useMemo(() => detectGradeUpAchievement(evidence), [evidence]);

  /* What is evaluated: the student's own pick once they make one, otherwise the
     type the documents settle automatically. Derived rather than written back into the form,
     so a later upload that changes the reading changes the answer with it. */
  const readValues = useMemo(() => readClaimValues(evidence), [evidence]);

  const claim = useMemo<AchievementIn>(() => {
    let routed = achievement;
    if (achievement.category === GRADE_UP && detectedAchievement) {
      routed = {
        ...achievement,
        grade_up_route: achievement.grade_up_route || detectedAchievement.route,
        grade_up_level: achievement.grade_up_level || detectedAchievement.level,
      };
    }
    return withReadValues(routed, readValues);
  }, [achievement, detectedAchievement, readValues]);

  /* Row labels by checklist code, to name the document a value or a reading
     belongs to in words rather than as a code. */
  const rowLabels = useMemo(() => {
    const labels: Record<string, string> = {};
    for (const item of [
      ...(result?.packet.required ?? []),
      ...(result?.packet.not_applicable ?? []),
    ]) {
      labels[item.code] = item.label;
    }
    return labels;
  }, [result]);

  const attachments = useMemo(() => {
    const byRow: Record<string, RowAttachment> = {};
    for (const item of evidence) {
      if (!item.attached_for) continue;
      const held = files.find((entry) => entry.id === item.document_id);
      byRow[item.attached_for] = {
        name: held?.file.name ?? item.source_label,
        readsAs: item.checklist_codes ?? [],
      };
    }
    return byRow;
  }, [evidence, files]);

  /* One place a read file is held once it is uploaded on a checklist row. `document_id` is a content hash, so
     re-attaching the same file replaces the held copy instead of listing it
     twice - the same rule the server keeps, upserting on (nomination_id,
     document_id) and storing one copy. */
  function holdEvidence(item: ExtractionResult, file: File): void {
    const id = item.document_id || `${file.name}:${file.size}:${file.lastModified}`;
    setEvidence((prior) => {
      const at = item.document_id
        ? prior.findIndex((held) => held.document_id === item.document_id)
        : -1;
      if (at === -1) return [...prior, item];
      const next = [...prior];
      next[at] = item;
      return next;
    });
    setFiles((prior) => [...prior.filter((held) => held.id !== id), { id, file }]);
  }

  function detachRow(code: string): void {
    const ids = new Set(
      evidence.filter((item) => item.attached_for === code).map((item) => item.document_id),
    );
    setEvidence((prior) => prior.filter((item) => item.attached_for !== code));
    setFiles((prior) => prior.filter((held) => !ids.has(held.id)));
  }

  /* A badge or share link for a file already read: the same file goes back with
     the link, and the fresh reading replaces the card on the row it was uploaded
     on. The server decides whether the link is opened and says why if not. */
  async function giveLink(documentId: string, url: string): Promise<void> {
    const held = files.find((entry) => entry.id === documentId);
    const reading = evidence.find((item) => item.document_id === documentId);
    if (!held || !reading) return;
    try {
      const read = await extractDocument(held.file, undefined, url);
      holdEvidence({ ...read, attached_for: reading.attached_for }, held.file);
      setError(null);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That link could not be checked.");
    }
  }

  async function attachToRow(code: string, file: File): Promise<void> {
    try {
      const read = await extractDocument(file);
      detachRow(code);
      holdEvidence({ ...read, attached_for: code }, file);
      setError(null);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That file could not be read.");
    }
  }

  async function handleSmartStartUpload(file: File): Promise<void> {
    setIsStartingUpload(true);
    try {
      const read = await extractDocument(file);
      const cat = startingCategory(read);
      setAchievement((prior) => ({
        ...prior,
        category: cat,
      }));
      holdEvidence(read, file);
      setError(null);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That file could not be read.");
    } finally {
      setIsStartingUpload(false);
    }
  }

  const run = useCallback(
    async (body: {
      profile: ProfileIn;
      achievement: AchievementIn;
      codes: string[];
      stated: string[];
    }) => {
      inFlight.current?.abort();
      const controller = new AbortController();
      inFlight.current = controller;
      try {
        setResult(
          await prepare(
            {
              profile: { ...body.profile, student_id: subjectId },
              achievement: body.achievement,
              supplied_document_codes: body.codes,
              stated_document_codes: body.stated,
              include_mapping: true,
            },
            controller.signal,
          ),
        );
        setError(null);
      } catch (cause) {
        if (cause instanceof DOMException && cause.name === "AbortError") return;
        setError(cause instanceof ApiError ? cause.message : "Something went wrong.");
      }
    },
    [subjectId],
  );

  useEffect(() => {
    if (!claim.category) {
      setResult(null);
      return;
    }
    const timer = window.setTimeout(
      () => run({ profile, achievement: claim, codes: suppliedCodes, stated: statedCodes }),
      DEBOUNCE_MS,
    );
    return () => window.clearTimeout(timer);
  }, [profile, claim, suppliedCodes, statedCodes, run]);

  async function saveDraft(): Promise<void> {
    if (!result) return;
    try {
      const created = await createNomination({
        category: achievement.category,
        title: achievement.title || "Untitled nomination",
        /* `evidence` rides along in the payload so the reviewer sees the values
           that were read and the issuer link for each document, beside the page
           itself. Without it they get pages with no reading and no link. */
        payload: { ...result, evidence },
        identity,
        student_note: achievement.student_note ?? "",
        student_note_english: noteEnglish,
        student_note_claims: noteClaims,
        note_confirmed: noteConfirmed,
      });

      /* Then the pages. Attached one at a time and reported rather than thrown:
         a draft that saved but whose third file was rejected is still a saved
         draft, and telling the student which one failed is more use than losing
         the lot. */
      const failed: string[] = [];
      for (const { file } of files) {
        try {
          await attachEvidence(created.id, file);
        } catch {
          failed.push(file.name);
        }
      }

      setNotice(
        failed.length === 0
          ? `Saved as draft ${created.id} with ${files.length} page(s) attached. ` +
              "Nothing has been submitted yet."
          : `Saved as draft ${created.id}, but these could not be attached: ` +
              `${failed.join(", ")}. Attach them again before submitting.`,
      );
      await refreshMine();
      setTab("mine");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not save the draft.");
    }
  }

  async function act(
    id: string,
    action: "submit" | "reopen",
    reuseNote = "",
  ): Promise<void> {
    try {
      const moved = await actOnNomination(id, action, "", reuseNote);
      setNotice(moved.outcome);
      setReuseAsk(null);
      await refreshMine();
      if (open?.id === id) setOpen(await readNomination(id));
    } catch (cause) {
      /* Not a fault to print. The server has stopped the submission to ask for
         something, and the interface's job is to collect it rather than to hand
         the student an error and no way forward. */
      const asking = needsReuseNote(cause);
      if (asking) {
        setError(null);
        setReuseAsk({ id, ...asking });
        return;
      }
      setError(cause instanceof ApiError ? cause.message : "That could not be done.");
    }
  }

  async function openOne(id: string): Promise<void> {
    try {
      setOpen(await readNomination(id));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not open that.");
    }
  }

  function handleSelectCategory(cat: string) {
    if (cat !== achievement.category) {
      setEvidence([]);
      setFiles([]);
      setAchievement({
        ...INITIAL_ACHIEVEMENT,
        category: cat,
      });
      setResult(null);
    }
  }

  function handleResetCategory() {
    setEvidence([]);
    setFiles([]);
    setAchievement(INITIAL_ACHIEVEMENT);
    setResult(null);
  }

  return (
    <div className="portal">
      <nav className="tabs" aria-label="Sections">
        <button
          className={`tab ${tab === "prepare" ? "tab--on" : ""}`}
          onClick={() => setTab("prepare")}
          type="button"
        >
          Prepare
        </button>
        <button
          className={`tab ${tab === "mine" ? "tab--on" : ""}`}
          onClick={() => setTab("mine")}
          type="button"
        >
          My nominations {mine.length > 0 && <span className="tab__count">{mine.length}</span>}
        </button>
      </nav>

      {error && <p className="notice notice--gap">{error}</p>}
      {notice && <p className="notice notice--met">{notice}</p>}

      {tab === "prepare" ? (
        !achievement.category ? (
          <>
            <StudentStartHub
              identity={identity}
              onSelectCategory={handleSelectCategory}
              onUploadDocument={handleSmartStartUpload}
              onOpenAllCategories={() => setIsCatModalOpen(true)}
              isUploading={isStartingUpload}
              categoryCount={categories.length}
            />

            <CategoryGrid
              categories={categories}
              selectedCategory={achievement.category}
              onSelectCategory={handleSelectCategory}
              onResetCategory={handleResetCategory}
              isModalOpen={isCatModalOpen}
              onOpenModal={() => setIsCatModalOpen(true)}
              onCloseModal={() => setIsCatModalOpen(false)}
            />
          </>
        ) : (
          <>
            <CategoryGrid
              categories={categories}
              selectedCategory={achievement.category}
              onSelectCategory={handleSelectCategory}
              onResetCategory={handleResetCategory}
              isModalOpen={isCatModalOpen}
              onOpenModal={() => setIsCatModalOpen(true)}
              onCloseModal={() => setIsCatModalOpen(false)}
            />

            <div className="grid">
              <div className="stack">

            <section className="panel">
              <header className="panel__head">
                <h2 className="panel__title">What are you claiming?</h2>
              </header>

              <div className="field">
                <div className="cat-selection-header">
                  <span className="field__label" style={{ marginBottom: 0 }}>Category Selected</span>
                  <button
                    type="button"
                    className="cat-repick-link"
                    onClick={() => setIsCatModalOpen(true)}
                  >
                    Change Category ↗
                  </button>
                </div>

                <div
                  className="selected-category-card"
                  onClick={() => setIsCatModalOpen(true)}
                  title={`Click to browse all ${categories.length} categories`}
                >
                  <div className="selected-category-card__left">
                    <span className="selected-category-card__badge">
                      {categories.find((item) => item.value === achievement.category)?.label ?? achievement.category}
                    </span>
                    <span className="selected-category-card__sub">
                      ✦ Click to browse all {categories.length} EDU-Revolution categories
                    </span>
                  </div>
                  <span className="selected-category-card__action">
                    Browse ⊞
                  </span>
                </div>
              </div>

            {isRpl && (
              <RplBranch
                achievement={achievement}
                courses={courses}
                onChange={setAchievement}
              />
            )}

            <label className="field">
              <span className="field__label">Title</span>
              <input
                className="field__input"
                value={achievement.title ?? ""}
                onChange={(event) => {
                  setTitleEdited(event.target.value.trim() !== "");
                  setAchievement({ ...achievement, title: event.target.value });
                }}
              />
            </label>

            <label className="field">
              <span className="field__label">Description</span>
              <textarea
                className="field__input field__input--area"
                rows={4}
                value={achievement.description ?? ""}
                onChange={(event) => {
                  setDescriptionEdited(event.target.value.trim() !== "");
                  setAchievement({ ...achievement, description: event.target.value });
                }}
              />
              {drafting ? (
                <span className="field__note">
                  Writing a title and description from your documents…
                </span>
              ) : (
                draftNote &&
                !(titleEdited && descriptionEdited) && (
                  <span className="field__note">{draftNote}</span>
                )
              )}
              <span className="field__note">
                Used to suggest candidate courses. The Head of School decides the mapping.
              </span>
            </label>

            <ProfileForm profile={profile} onChange={setProfile} />
          </section>
          </div>

          <div className="stack">
            {result && <Tally rows={result.eligibility} />}
            {result && (
              <RecordEvidence
                stated={result.packet.stated_on_record}
                pending={result.packet.pending}
              />
            )}
            {/* The checklist sits directly above the drop zone on purpose: what
                the packet needs, then the place you attach it. It used to sit
                three panels below, with its own list duplicated up here. */}
            {result && (
              <DocumentPacket
                packet={result.packet}
                onAttach={attachToRow}
                onDetach={detachRow}
                attachments={attachments}
              />
            )}
            {/* Automatic Document Intelligence settles the achievement type and tier */}
            {result && isGradeUp && (
              <GradeUpBranch
                achievement={claim}
                detected={detectedAchievement}
                onChange={setAchievement}
              />
            )}
            {result && (
              <ClaimDetails
                achievement={achievement}
                claim={claim}
                read={readValues}
                labels={rowLabels}
                onChange={setAchievement}
              />
            )}
            {result && (
              <Evidence
                results={evidence}
                labels={rowLabels}
                currentCategory={achievement.category}
                onCategoryChosen={(category) =>
                  setAchievement((prior) => ({ ...prior, category }))
                }
                onCleared={() => {
                  setEvidence([]);
                  setFiles([]);
                }}
                onLink={giveLink}
              />
            )}
            {/* The criteria ledger is not here, and that is deliberate. The
                University publishes the criteria as its own document, so a student
                reading this screen already has them; reproducing the thresholds
                row by row put the rulebook between them and the three things they
                came to do - attach evidence, see the suggested courses, submit.
                The tally above still answers "what can I claim", which is the
                personalised half and the half no PDF can give them.

                The reviewer portal keeps the ledger. Checking a claim against the
                published criteria is the Standing Committee's actual job, and
                theirs is the screen where the thresholds belong. */}
            {/* Beside the evidence rather than in the claim form on the left. The
                note is about the documents - which page, which minute, which
                client - and it is written by a person for a person, which the
                claim form's fields are not. */}
            <NoteField
              achievement={achievement}
              note={result?.note}
              english={noteEnglish}
              claims={noteClaims}
              confirmed={noteConfirmed}
              onChange={setAchievement}
              onEnglishChange={setNoteEnglish}
              onClaimsChange={setNoteClaims}
              onConfirmedChange={setNoteConfirmed}
            />

            {result && <CourseMapping mapping={result.mapping} />}

            <button
              className="button button--primary"
              type="button"
              onClick={saveDraft}
              disabled={!result || !noteConfirmed}
            >
              Save as draft
            </button>
            <p className="fineprint">
              {noteConfirmed
                ? "Saving does not submit. You confirm and submit from “My nominations”."
                : "Write your note and confirm its English version above, then you can save."}
            </p>
          </div>
        </div>
        </>
        )
      ) : (
        <div className="grid">
          <section className="panel">
            <header className="panel__head">
              <h2 className="panel__title">My nominations</h2>
            </header>
            {mine.length === 0 && <p className="readout__empty">Nothing saved yet.</p>}
            <ul className="queue">
              {mine.map((item) => (
                <li key={item.id}>
                  <button className="queue__row" type="button" onClick={() => openOne(item.id)}>
                    <span className="queue__title">{item.title}</span>
                    <StageBadge stage={item.stage} label={item.stage_label} />
                    <span className="queue__meta">{whenMoment(item.updated_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>

          <div className="stack">
            {open ? (
              <>
              <JourneyStepper stage={open.stage} stageLabel={open.stage_label} history={open.history} />

              <section className="panel">
                <header className="panel__head">
                  <h2 className="panel__title">{open.title}</h2>
                  <StageBadge stage={open.stage} label={open.stage_label} />
                </header>

                {/* The note on the latest move, which is only a thing to change when
                    that move sent the nomination back. A reviewer's note on passing
                    it on, or on accepting it, is not an instruction to the student. */}
                {open.reason && (open.stage === "returned" || open.stage === "rejected") && (
                  <div className="notice notice--unknown">
                    <strong>
                      {open.stage === "returned" ? "What to change:" : "Why it was not accepted:"}
                    </strong>{" "}
                    {open.reason}
                  </div>
                )}

                <div className="actions">
                  {open.available_actions.includes("submit") && (
                    <button
                      className="button button--primary"
                      type="button"
                      onClick={() => act(open.id, "submit")}
                    >
                      Confirm and submit
                    </button>
                  )}
                  {open.available_actions.includes("reopen") && (
                    <button
                      className="button"
                      type="button"
                      onClick={() => act(open.id, "reopen")}
                    >
                      Reopen for changes
                    </button>
                  )}
                  {open.available_actions.length === 0 && (
                    <p className="fineprint">
                      Nothing for you to do here while it is with a reviewer.
                    </p>
                  )}
                </div>

                {reuseAsk?.id === open.id && (
                  <ReuseDeclaration
                    ask={reuseAsk}
                    onCancel={() => setReuseAsk(null)}
                    onDeclare={(note) => act(open.id, "submit", note)}
                  />
                )}

                <History entries={open.history} />
              </section>

              <EvidenceViewer
                key={`student-evidence-${open.id}`}
                nominationId={open.id}
                readings={(open.payload as any)?.evidence ?? []}
                studentIdentity={open.identity}
              />

              {/* Shown to the student too, and shown before they submit rather
                  than raised at them afterwards. Knowing a certificate is already
                  carrying a nomination is something to act on; learning it from a
                  return three weeks later is not (design rules §2, rule 7). */}
              <PriorClaims claims={open.prior_claims} />

              {/* Shown to the student for the same reason, and it is remediation
                  rather than an accusation: the usual cause of a name that does
                  not match is a page from the wrong file, which takes a minute to
                  fix now and three weeks to fix by return. The wording is the
                  same wording the reviewer reads, and it settles nothing about
                  either document. */}
              <NameCheck check={open.name_check} />
              </>
            ) : (
              <section className="panel">
                <p className="readout__empty">Choose a nomination to see its history.</p>
              </section>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/* Which of the nine tabled achievements this is, and its level.
 *
 * Grade Upgradation is nine schemes sharing one name, and the benefit is a cell,
 * not a category: a patent is read as filed / published / granted, a competition
 * by tier and position, a proctored certification by the grade already held. Ask
 * neither and the only honest answer is the general one.
 *
 * The lists come from the server because the table lives in matrices.py. A copy
 * here would drift from it the first time a row changed, and nobody would notice
 * until a student was shown a benefit the Unive/* Automatic Recognition of Grade Upgradation Route & Standing Level.
 *
 * Rather than interrogating the student with manual dropdowns, the system's
 * Deep Intelligence analyzes all uploaded certificates, admit cards, publications,
 * or patents and automatically populates the achievement type and tier.
 */
function GradeUpBranch({
  achievement,
  detected,
  onChange,
}: {
  achievement: AchievementIn;
  detected: DetectedGradeUp | null;
  onChange: (next: AchievementIn) => void;
}) {
  const [routes, setRoutes] = useState<GradeUpRoute[]>([]);
  const [picking, setPicking] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetchGradeUpRoutes(controller.signal)
      .then((body) => setRoutes(body.routes))
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  const chosen = routes.find((route) => route.value === achievement.grade_up_route);

  // If detected, render the zero-manual-input AI confirmation card
  if (detected) {
    /* The route the claim is evaluated on, and its level. A level the document
       does not state is left for the student to pick right here - never filled in
       with a guess that reads as something the page said. */
    const effectiveRoute = routes.find(
      (route) => route.value === (achievement.grade_up_route || detected.route),
    );
    const level = achievement.grade_up_level || detected.level;
    const levelOptions = effectiveRoute?.levels ?? [];
    return (
      <section className="panel auto-intel-panel">
        <header className="panel__head">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", width: "100%" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <span style={{ fontSize: "1.2rem" }}>⚡</span>
              <h2 className="panel__title" style={{ margin: 0 }}>AI Auto-Detected Achievement</h2>
            </div>
            <span className="auto-intel-pill">✓ Extracted from Document</span>
          </div>
        </header>

        <div className="auto-intel-grid">
          <div className="auto-intel-item">
            <span className="auto-intel-item__label">Achievement Type</span>
            <strong className="auto-intel-item__val">
              {chosen?.label ?? detected.routeLabel}
            </strong>
          </div>

          <div className="auto-intel-item">
            <span className="auto-intel-item__label">Recognised Merit Level</span>
            {level ? (
              <strong className="auto-intel-item__val auto-intel-item__val--highlight">{level}</strong>
            ) : levelOptions.length > 0 ? (
              <select
                className="field__input"
                aria-label="Level"
                value=""
                onChange={(event) =>
                  onChange({
                    ...achievement,
                    grade_up_route: achievement.grade_up_route || detected.route,
                    grade_up_level: event.target.value,
                  })
                }
              >
                <option value="">Choose the level (not printed on the document)</option>
                {levelOptions.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            ) : (
              <strong className="auto-intel-item__val">Not stated</strong>
            )}
          </div>
        </div>

        <div className="auto-intel-footer">
          <span className="auto-intel-source">
            Read from <strong>{detected.sourceLabel}</strong>
            {level ? "" : " · pick the level above"}
          </span>
          <button
            type="button"
            className="cat-repick-link"
            onClick={() => setPicking(!picking)}
          >
            {picking ? "Lock Auto-Detection 🔒" : "Manual Override ⚙"}
          </button>
        </div>

        {picking && (
          <div className="manual-override-box">
            <label className="field">
              <span className="field__label">Override Achievement Type</span>
              <select
                className="field__input"
                value={achievement.grade_up_route ?? ""}
                onChange={(event) =>
                  onChange({
                    ...achievement,
                    grade_up_route: event.target.value,
                    grade_up_level: "",
                  })
                }
              >
                {routes.map((route) => (
                  <option key={route.value} value={route.value}>
                    {route.label}
                  </option>
                ))}
              </select>
            </label>

            {chosen && chosen.levels.length > 0 && (
              <label className="field">
                <span className="field__label">Override Level</span>
                <select
                  className="field__input"
                  value={achievement.grade_up_level ?? ""}
                  onChange={(event) =>
                    onChange({ ...achievement, grade_up_level: event.target.value })
                  }
                >
                  {chosen.levels.map((level) => (
                    <option key={level} value={level}>
                      {level}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
        )}
      </section>
    );
  }

  // If no document uploaded yet, render active AI waiting state instead of manual interrogation
  return (
    <section className="panel auto-intel-panel">
      <div className="auto-intel-empty-state">
        <div className="auto-intel-empty-state__icon">⚡</div>
        <div className="auto-intel-empty-state__content">
          <strong>Deep Document Intelligence Active</strong>
          <p>
            Upload your certificate, admit card, research publication, or patent in the checklist below.
            The system will automatically read and classify your achievement type, competition tier, and eligible grade upgrade without manual entry.
          </p>
          <button
            type="button"
            className="cat-repick-link"
            style={{ marginTop: "4px", textAlign: "left" }}
            onClick={() => setPicking(!picking)}
          >
            {picking ? "Hide Manual Form ▴" : "Or specify manually if pre-filling ▾"}
          </button>
        </div>
      </div>

      {picking && (
        <div className="manual-override-box">
          <label className="field">
            <span className="field__label">Achievement Type</span>
            <select
              className="field__input"
              value={achievement.grade_up_route ?? ""}
              onChange={(event) =>
                onChange({
                  ...achievement,
                  grade_up_route: event.target.value,
                  grade_up_level: "",
                })
              }
            >
              <option value="">Not stated</option>
              {routes.map((route) => (
                <option key={route.value} value={route.value}>
                  {route.label}
                </option>
              ))}
            </select>
          </label>

          {chosen && chosen.levels.length > 0 && (
            <label className="field">
              <span className="field__label">Level</span>
              <select
                className="field__input"
                value={achievement.grade_up_level ?? ""}
                onChange={(event) =>
                  onChange({ ...achievement, grade_up_level: event.target.value })
                }
              >
                <option value="">Not stated</option>
                {chosen.levels.map((level) => (
                  <option key={level} value={level}>
                    {level}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      )}
    </section>
  );
}

/* Picking the course rather than spelling it.
 *
 * This was a text box with the placeholder "Course code", which asked a student
 * to remember a string like INT395 exactly and gave no way to check it. The list
 * is what the system actually holds, so a chosen course is one the retriever can
 * rank against - and the code and title travel together, which is how anyone
 * outside a timetable actually recognises a course.
 *
 * It stays open, though. The corpus is a file drop and holds whatever has been
 * transcribed into it; a student whose course is missing must still be able to
 * name it, so the last option hands back a text field. A shorter list must never
 * become a shorter set of things a student is allowed to claim.
 */
function CoursePicker({
  courses,
  value,
  onChange,
}: {
  courses: CourseOption[];
  value: string;
  onChange: (code: string) => void;
}) {
  const known = courses.some((course) => course.code === value);
  /* Typed mode is entered by choosing it, and also whenever the value on record
     is not one of the listed courses - a draft reopened after the corpus changed
     must not silently lose the course the student named. */
  const [typing, setTyping] = useState(false);
  const free = typing || (value !== "" && !known);

  return (
    <label className="field">
      <span className="field__label">Course you want the exemption in</span>

      {free ? (
        <input
          className="field__input"
          value={value}
          placeholder="Course code"
          autoFocus={typing}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <select
          className="field__input"
          value={value}
          onChange={(event) => {
            if (event.target.value === OTHER_COURSE) {
              setTyping(true);
              onChange("");
              return;
            }
            onChange(event.target.value);
          }}
        >
          <option value="">Choose a course</option>
          {courses.map((course) => (
            <option key={course.code} value={course.code}>
              {course.code} — {course.title}
            </option>
          ))}
          <option value={OTHER_COURSE}>Another course — type the code</option>
        </select>
      )}

      <span className="field__note">
        {free && courses.length > 0 && (
          <>
            <button
              className="linkish"
              type="button"
              onClick={() => {
                setTyping(false);
                onChange("");
              }}
            >
              Choose from the list instead
            </button>{" "}
            ·{" "}
          </>
        )}
        The exemption is granted in one course only, and approval still requires B+
        in the RPL examination.
      </span>
    </label>
  );
}

/* The RPL question that changes the whole packet. Asked before anything else,
   because the answer decides whether there is a document to ask for at all. */
function RplBranch({
  achievement,
  courses,
  onChange,
}: {
  achievement: AchievementIn;
  courses: CourseOption[];
  onChange: (next: AchievementIn) => void;
}) {
  const onRecord = achievement.rests_on_academic_record ?? false;
  return (
    <div className="branch">
      <span className="field__label">What is this exemption based on?</span>
      <label className={`choice ${onRecord ? "choice--on" : ""}`}>
        <input
          type="radio"
          name="rpl-basis"
          checked={onRecord}
          onChange={() => onChange({ ...achievement, rests_on_academic_record: true })}
        />
        <span className="choice__name">My academic record</span>
        <span className="choice__blurb">
          CGPA, or CGPA with the marks in particular subjects. Nothing to upload — the
          Standing Committee reads these from UMS.
        </span>
      </label>
      <label className={`choice ${!onRecord ? "choice--on" : ""}`}>
        <input
          type="radio"
          name="rpl-basis"
          checked={!onRecord}
          onChange={() => onChange({ ...achievement, rests_on_academic_record: false })}
        />
        <span className="choice__name">Learning held outside the University</span>
        <span className="choice__blurb">
          A certificate, employment or training the University does not already hold.
          That needs evidence and a syllabus to map.
        </span>
      </label>

      <CoursePicker
        courses={courses}
        value={achievement.claimed_course_code ?? ""}
        onChange={(code) => onChange({ ...achievement, claimed_course_code: code })}
      />
    </div>
  );
}

/* `RecordEvidence` used to live here and now lives in `components/Panels.tsx`,
   beside the packet meter it is the counterweight to. The reviewer portal mounts
   the packet and had no way to see what the student stated on record; one copy,
   mounted by both, is what fixes that. */

/* The box a student writes in when a document in this packet already backs an
 * accepted nomination.
 *
 * The submission is stopped, not refused: `docs/data_gaps.md` §7 records that the
 * guide does not say whether one achievement may back two benefits, so nothing
 * here rules the claim out. It asks, and what is written travels to the Committee
 * on the transition. The server's own sentence is shown verbatim rather than
 * paraphrased — the wording that explains a stop is the wording the hard-rule
 * tests check, and a second copy in the browser is a second thing to keep true.
 */
function ReuseDeclaration({
  ask,
  onDeclare,
  onCancel,
}: {
  ask: NeedsDeclaration;
  onDeclare: (note: string) => void;
  onCancel: () => void;
}) {
  const [note, setNote] = useState("");
  const written = note.trim();

  return (
    <div className="reuse">
      <p className="reuse__message">{ask.message}</p>

      {ask.documents.length > 0 && (
        <ul className="reuse__uses">
          {ask.documents.map((use) => (
            <li key={use}>{use}</li>
          ))}
        </ul>
      )}

      <label className="field">
        <span className="field__label">Why this claim is different</span>
        <textarea
          className="field__input"
          rows={3}
          value={note}
          onChange={(event) => setNote(event.target.value)}
          placeholder="The first was a duty leave; this is course equivalence."
        />
      </label>

      <div className="actions">
        {/* Still the student's own action, taken twice: the stop does not carry
            the earlier confirmation forward (design rules §2, rule 6). */}
        <button
          className="button button--primary"
          type="button"
          disabled={written.length === 0}
          onClick={() => onDeclare(written)}
        >
          Submit with this declaration
        </button>
        <button className="button" type="button" onClick={onCancel}>
          Not now
        </button>
      </div>
    </div>
  );
}
