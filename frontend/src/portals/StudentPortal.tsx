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

import { ShareBar } from "../components/Charts";
import { OUTCOME_SEGMENTS, outcomeCounts } from "../components/chartKit";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  actOnNomination,
  attachEvidence,
  cannotApply,
  checkHeldPage,
  createNomination,
  draftClaim,
  extractDocument,
  fetchCategories,
  fetchCourses,
  listNominations,
  fetchGradeUpLearned,
  fetchGradeUpRoutes,
  needsReuseNote,
  needsVerification,
  notCheckedList,
  openCategories,
  prepare,
  readNomination,
  researchAgain,
  updateNomination,
} from "../api/client";
import type {
  CannotApply,
  NeedsDeclaration,
  NeedsVerification,
  NotCheckedIn,
} from "../api/client";
import type {
  AchievementIn,
  CategoryOption,
  CourseOption,
  ExtractionResult,
  GradeUpRoute,
  LearnedLevel,
  Identity,
  NominationDetail,
  NominationSummary,
  NotCheckedEntry,
  PrepareResponse,
  ProfileIn,
  ResearchAgain,
  ResearchFinding,
  SubmissionGate,
  SuggestionSet,
} from "../api/types";
import { EMPTY_IDENTITY } from "../api/types";
import { DocumentPacket, RecordEvidence } from "../components/Panels";
import type { RowAttachment } from "../components/Panels";
import type { PageSource } from "../components/PageView";
import { NoteField } from "../components/StudentNote";
import { MAX_DESCRIPTION, OTHER_DOCUMENT, OTHER_DOCUMENT_LABEL } from "../extraDocument";
import { LevelChoice, NotInTableNote, RouteChoice } from "./GradeUpChoice";
import { OTHER_ROUTE, routeLabel } from "./gradeUp";
import { PriorClaims } from "../components/PriorClaims";
import { ProfileForm } from "../components/ProfileForm";
import { changed, useLatest, usePoll } from "../usePoll";
import { ClaimDetails } from "./ClaimDetails";
import { readClaimValues, withReadValues } from "./claimValues";
import { Evidence } from "./Evidence";
import { History, StageBadge, whenMoment } from "./Shared";
import { JourneyStepper } from "../components/JourneyStepper";
import { EvidenceViewer } from "../components/EvidenceViewer";
import { DocumentAlerts } from "../components/DocumentAlerts";
import { CategoryHeader, CategoryPicker } from "../components/CategoryGrid";
import { GateNotice } from "../components/GateNotice";
import { Overlay } from "../components/Overlay";
import { SendCheck } from "../components/SendCheck";
import { StudentStartHub } from "../components/StudentStartHub";
import { documentTypeLabel } from "../plain";
import { endedHoldsNotShown, rememberShown } from "../endedHolds";
import { useBackStep } from "../backSteps";

const RPL = "recognition_of_prior_learning";
const GRADE_UP = "grade_upgradation";
const OTHER_COURSE = "__other__";

const DEBOUNCE_MS = 220;

/* The server's cap on a claim's description (MAX_CLAIM_DESCRIPTION_CHARS in
   src/api/models.py). Held at the box, so a long one stops at the limit rather
   than failing the save. */
const MAX_DESCRIPTION_CHARS = 5000;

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

/* How often the portal asks again while the server researches a credential on its
   own machine, and for how long before it stops asking. A lookup reads a few pages
   and runs the local model once, which takes tens of seconds on the 4 GB card. */
const RESEARCH_POLL_MS = 3000;
const RESEARCH_POLL_LIMIT = 80;

/* The Grade Upgradation route and level the server read off the most recent
   document that states one (src/research/levels.py). This used to be a chain of
   regular expressions here; the server reads the same page once, is tested, and
   sends the answer with the rest of the finding. */
interface DetectedGradeUp {
  route: string;
  level: string;
}

function researchedGradeUp(evidence: ExtractionResult[]): DetectedGradeUp | null {
  for (const item of [...evidence].reverse()) {
    const pick = item.research?.pick;
    if (pick?.grade_up_route) {
      return {
        route: pick.grade_up_route,
        level: pick.grade_up_level,
      };
    }
    /* Read by the server whichever category ranked first, so a student who chose
       Grade Upgradation sees the type the page shows (7 October 2026). */
    const read = item.research?.grade_up;
    if (read?.route) return { route: read.route, level: read.level };
  }
  return null;
}

/* What a dropped document opens the form with: Deep Document Intelligence's pick -
   the category, and the route, level, course and kind of equivalence that go with
   it - or, when the research layer could not run, the plain ranking's first
   category. Every part stays editable, and choosing another category is one click. */
function startingClaim(
  research: ResearchFinding | null | undefined,
  ranking: SuggestionSet | undefined,
): Partial<AchievementIn> {
  const pick = research?.pick;
  if (!pick) return { category: ranking?.suggestions?.[0]?.category ?? "" };
  return {
    category: pick.category,
    grade_up_route: pick.grade_up_route,
    grade_up_level: pick.grade_up_level,
    claimed_course_code: pick.claimed_course_code,
    ...(pick.seeks_full_course_equivalence === null
      ? {}
      : { seeks_full_course_equivalence: pick.seeks_full_course_equivalence }),
  };
}

/* The claim a saved draft was prepared from, without the values it left unset.
   A null kept here would read as "the student cleared it" and stop a value read
   off the pages from filling the field, which is not what was saved. */
function savedClaim(claim: Partial<AchievementIn> | undefined): Partial<AchievementIn> {
  return Object.fromEntries(
    Object.entries(claim ?? {}).filter(([, value]) => value !== null && value !== undefined),
  ) as Partial<AchievementIn>;
}

/* One fact's value off a finding, or "" when the finding does not carry it. */
function factOf(research: ResearchFinding | null | undefined, label: string): string {
  return research?.facts.find((fact) => fact.label === label)?.value ?? "";
}

/* Whether a receipt's payee and a certificate's issuer name one organisation: every
   word of the shorter name is in the longer - "Oracle" in "Oracle University",
   "Coursera" in "Coursera Inc.". Anything less is asked about, never assumed. */
function sameOrganisation(payee: string, issuer: string): boolean {
  const words = (name: string) => name.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  const [shorter, longer] = [words(payee), words(issuer)].sort((a, b) => a.length - b.length);
  return shorter.length > 0 && shorter.every((word) => longer.includes(word));
}

function withoutKeys(record: Record<string, string>, keys: string[]): Record<string, string> {
  const kept = { ...record };
  for (const key of keys) delete kept[key];
  return kept;
}

type Tab = "prepare" | "mine";

export function StudentPortal({
  subjectId,
  example,
  standing,
  profileOpen,
  onProfileOpen,
  onProfileClose,
  onSignOut,
}: {
  subjectId: string;
  /* The profile box, opened from the student's name in the top bar or from the
     standing line beside the claim. It holds the standing the rules read, so
     it belongs to this portal even though the top bar opens it. */
  profileOpen: boolean;
  onProfileOpen: () => void;
  onProfileClose: () => void;
  onSignOut: () => void;
  /* The server's worked example for this handle. Seeds the form so a
     demonstration does not open on somebody typing their own name; every field
     stays editable, because in production the student is still the source. */
  example?: Identity;
  /* The standing held against the same handle. Same seam, same caveat: stated,
     never verified, and the reviewer confirms it in UMS regardless. */
  standing?: ProfileIn;
}) {
  const [tab, setTab] = useState<Tab>("prepare");
  // The browser's Back from "My nominations" returns to the claim being prepared.
  useBackStep(tab !== "prepare", () => setTab("prepare"));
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
  /* Holds whose deadline has passed, being said once in a box (see endedHolds.ts).
     Empty once the student closes it. */
  const [endedHolds, setEndedHolds] = useState<NominationSummary[]>([]);
  const [open, setOpen] = useState<NominationDetail | null>(null);
  /* Set when a submission was stopped because a document in the packet already
     backs an accepted nomination. Holds what the server said and which
     nomination it was about, so the declaration is written and retried in place
     rather than the student being sent back to the start. */
  const [reuseAsk, setReuseAsk] = useState<
    ({ id: string } & NeedsDeclaration) | null
  >(null);
  /* Set when a send was stopped because the draft misses a published bar - a
     CGPA below the category's floor, say. The reasons are shown in the panel for
     that nomination rather than as an error with no way on. */
  const [cannotSend, setCannotSend] = useState<({ id: string } & CannotApply) | null>(null);
  /* Set when a send was stopped because a document the issuer's site could check is
     neither checked nor explained. The box it opens lets each one be verified or
     given a reason in place, and sends again. */
  const [checkAsk, setCheckAsk] = useState<({ id: string } & NeedsVerification) | null>(null);
  /* Why a document the issuer's site could check was not checked, by document id,
     as the student gave it on the document's card. Saved with the draft. */
  const [notChecked, setNotChecked] = useState<Record<string, NotCheckedEntry>>({});
  /* Which categories the student's standing can apply under, by category, asked
     of the server whenever the standing changes. Empty until the first answer:
     nothing is closed on the strength of a guess, and the server checks again
     when a draft is saved and when it is sent. */
  const [gates, setGates] = useState<Record<string, SubmissionGate>>({});
  const [whyOpen, setWhyOpen] = useState(false);
  /* Carried across nominations within a session: a student filling their second
     one should not retype their own name and registration number. */
  const [identity, setIdentity] = useState<Identity>(example ?? EMPTY_IDENTITY);
  const [isCatModalOpen, setIsCatModalOpen] = useState(false);
  const [isStartingUpload, setIsStartingUpload] = useState(false);
  /* What a file dropped on the start page was read as, when it named no category:
     said in the category box that opens for the student to choose. */
  const [startRead, setStartRead] = useState("");
  /* The draft the Prepare form is editing, when it was opened from "My
     nominations" rather than started fresh. Saving then replaces that draft
     instead of creating a second one. */
  const [editingId, setEditingId] = useState<string | null>(null);
  /* True when the nomination being edited is on hold: the student is adding what a
     reviewer asked for, and saving keeps it on hold until they send it back. */
  const [editingHold, setEditingHold] = useState(false);

  const inFlight = useRef<AbortController | null>(null);
  /* The category the first upload opened the form in, so a finished lookup can
     move it - and only while the student has not chosen another. */
  const autoPick = useRef<{ documentId: string; category: string } | null>(null);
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

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      openCategories(profile, controller.signal)
        .then((body) => setGates(body.categories))
        .catch(() => undefined);
    }, DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [profile]);

  /* `open` is read inside the poll but must not restart it, or the interval is
     torn down and recreated on every change to the panel. A ref keeps the poll
     callback stable while still seeing the current value. */
  const openRef = useLatest(open);

  const refreshMine = useCallback(async () => {
    try {
      const fresh = (await listNominations()).nominations;
      // A deadline passing changes nothing a reviewer wrote, so `ended` is part of
      // the key: without it a student watching the page keeps an out-of-date nudge.
      setMine((prior) =>
        changed(prior, fresh, (item) => `${item.id}:${item.stage}:${item.updated_at}:${item.hold?.ended ?? ""}`)
          ? fresh
          : prior,
      );

      // Remembered as shown when it is found, not when the box is closed: a student
      // who signs out without closing it has still been told.
      const ended = endedHoldsNotShown(fresh);
      if (ended.length > 0) {
        rememberShown(ended);
        setEndedHolds((prior) => [...prior, ...ended.filter((item) => !prior.some((shown) => shown.id === item.id))]);
      }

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
            item.attached_for &&
            item.attached_for !== OTHER_DOCUMENT &&
            !(item.checklist_codes ?? []).includes(item.attached_for)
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
    /* No category yet - the start page, or just after "All categories" - is
       nothing to draft for: the server refuses a draft without one (a 422 in the
       log each time the student stepped back, 26 September 2026). */
    if (!readingsKey || !latest.category || (latest.titleEdited && latest.descriptionEdited)) return;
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
          /* Said even when nothing was filled in. Two empty boxes and no reason
             read as the drafter being broken, when the pages named nothing - a
             picture read as blank, say - and the student has to type both. */
          setDraftNote(draft.note);
          if (draft.source === "none") return;
          const now = draftInputs.current;
          setAchievement((prior) => ({
            ...prior,
            title: now.titleEdited ? prior.title : draft.title,
            description: now.descriptionEdited ? prior.description : draft.description,
          }));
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

  /* The achievement type and level the server read off the documents, used until
     the student picks their own. */
  const detectedAchievement = useMemo(() => researchedGradeUp(evidence), [evidence]);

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
    labels[OTHER_DOCUMENT] = OTHER_DOCUMENT_LABEL;
    return labels;
  }, [result]);

  /* What the student says their extra document is. Typed before the file is
     chosen it waits here; once the file is on the row it travels with the file's
     reading, so a draft reopened later shows the same words. */
  const [extraDraft, setExtraDraft] = useState("");
  const extraItem = evidence.find((item) => item.attached_for === OTHER_DOCUMENT);
  const extraLabel = extraItem?.student_label ?? extraDraft;
  function setExtraLabel(text: string): void {
    const words = text.slice(0, MAX_DESCRIPTION);
    setExtraDraft(words);
    setEvidence((prior) =>
      prior.map((item) =>
        item.attached_for === OTHER_DOCUMENT ? { ...item, student_label: words } : item,
      ),
    );
  }

  /* Where a file on this screen can be shown back from, for its View button: the
     copy still in this browser, or - for a page the draft being edited already
     holds - the server's copy of it. */
  const pageOf = useCallback(
    (documentId: string): PageSource | null => {
      const held = files.find((entry) => entry.id === documentId);
      if (held) return { file: held.file };
      return editingId ? { nominationId: editingId, documentId } : null;
    },
    [files, editingId],
  );

  const attachments = useMemo(() => {
    const byRow: Record<string, RowAttachment> = {};
    for (const item of evidence) {
      if (!item.attached_for) continue;
      const held = files.find((entry) => entry.id === item.document_id);
      byRow[item.attached_for] = {
        name: held?.file.name ?? documentTypeLabel(item.document_type),
        readsAs: item.checklist_codes ?? [],
        page: pageOf(item.document_id) ?? undefined,
      };
    }
    return byRow;
  }, [evidence, files, pageOf]);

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
    unpair(ids);
  }

  /* A badge or share link for a file already read: the same file goes back with
     the link, and the fresh reading replaces the card on the row it was uploaded
     on. The server decides whether the link is opened and says why if not. */
  async function giveLink(documentId: string, url: string): Promise<void> {
    const held = files.find((entry) => entry.id === documentId);
    const reading = evidence.find((item) => item.document_id === documentId);
    if (!reading) return;
    if (held) {
      const read = await extractDocument(held.file, undefined, url, true);
      holdEvidence(
        { ...read, attached_for: reading.attached_for, student_label: reading.student_label },
        held.file,
      );
      setError(null);
      return;
    }
    /* A page a saved draft already holds: the file is on the server, so only the
       link goes, and the answer replaces the card's reading. */
    if (!editingId) return;
    const read = await checkHeldPage(editingId, documentId, url);
    setEvidence((prior) =>
      prior.map((item) =>
        item.document_id === documentId
          ? { ...read, attached_for: item.attached_for, student_label: item.student_label }
          : item,
      ),
    );
    setError(null);
  }

  function giveReason(documentId: string, entry: NotCheckedEntry | null): void {
    setNotChecked((prior) => {
      const next = { ...prior };
      if (entry) next[documentId] = entry;
      else delete next[documentId];
      return next;
    });
  }

  async function attachToRow(code: string, file: File): Promise<void> {
    try {
      const read = await extractDocument(file);
      detachRow(code);
      holdEvidence(
        { ...read, attached_for: code, ...(code === OTHER_DOCUMENT ? { student_label: extraLabel } : {}) },
        file,
      );
      setError(null);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That file could not be read.");
    }
  }

  async function handleSmartStartUpload(file: File): Promise<void> {
    setIsStartingUpload(true);
    try {
      const read = await extractDocument(file);
      const start = startingClaim(read.research, read.suggested_categories);
      autoPick.current = start.category
        ? { documentId: read.document_id, category: start.category }
        : null;
      setAchievement((prior) => ({ ...prior, ...start }));
      holdEvidence(read, file);
      setError(null);
      if (!start.category) {
        /* Read, but nothing on it says which benefit it is for - a certificate of
           taking part in a contest, say. The file is kept and the student chooses.
           Until 7 October 2026 the page did nothing at all here, which read as the
           file not having been detected. */
        const said = `Read: ${read.research?.headline || documentTypeLabel(read.document_type)}.`;
        setStartRead(said);
        setNotice(`${said} Choose the category to claim it under.`);
        setIsCatModalOpen(true);
      }
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That file could not be read.");
    } finally {
      setIsStartingUpload(false);
    }
  }

  /* A credential the server did not know yet is researched on its own machine
     after the upload returns (src/research/lookup.py). Until that finishes the
     finding says "researching"; asking again every few seconds brings the answer
     in, and the form moves to the category that now fits - unless the student has
     chosen a category of their own since, which always wins. */
  const achievementNow = useLatest(achievement);
  /* Which receipt pays for which certificate (certificate id to receipt id), and the
     receipts the student said paid for none of them. Read below. */
  const [feeFrom, setFeeFrom] = useState<Record<string, string>>({});
  const [unpaired, setUnpaired] = useState<string[]>([]);
  const feeFromNow = useLatest(feeFrom);
  const researchingKey = evidence
    .filter((item) => item.research?.status === "researching")
    .map((item) => item.document_id)
    .join("|");
  useEffect(() => {
    if (!researchingKey) return;
    let stopped = false;
    let ticks = 0;
    const timer = window.setInterval(async () => {
      ticks += 1;
      for (const documentId of researchingKey.split("|")) {
        let settled: { research: ResearchFinding; ranking?: SuggestionSet } | null = null;
        try {
          // With the receipt paying for it, or the answer would drop the fee it set.
          const again = await researchAgain(documentId, undefined, feeFromNow.current[documentId]);
          if (again.research.status !== "researching") {
            settled = { research: again.research, ranking: again.suggested_categories };
          } else if (ticks < RESEARCH_POLL_LIMIT) {
            continue;
          }
        } catch {
          /* 404 after a restart, 503 when research cannot run: keep what the
             upload already showed and stop asking about this file. */
        }
        if (stopped) return;
        setEvidence((prior) =>
          prior.map((item) => {
            if (item.document_id !== documentId || !item.research) return item;
            if (settled) {
              return {
                ...item,
                research: settled.research,
                suggested_categories: settled.ranking ?? item.suggested_categories,
              };
            }
            return { ...item, research: { ...item.research, status: "unavailable" } };
          }),
        );
        const auto = autoPick.current;
        if (
          settled &&
          auto &&
          auto.documentId === documentId &&
          achievementNow.current.category === auto.category
        ) {
          const next = startingClaim(settled.research, settled.ranking);
          if (next.category) {
            autoPick.current = { documentId, category: next.category };
            setAchievement((prior) => ({ ...prior, ...next }));
          }
        }
      }
    }, RESEARCH_POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [researchingKey, achievementNow, feeFromNow]);

  /* A receipt in the packet sets the fee of the certificate it paid for, where
     nothing else knows that fee (src/research/receipt.py). The pairing is made
     without asking only when it is plain: one certificate waiting for a fee, and
     the receipt's payee is that certificate's issuer. Anything else is asked, with
     "None of these" - a semester fee receipt pays for no certificate, and its
     amount must not become one's fee. A receipt pays for one certificate at most. */
  const receipts = evidence.filter(
    (item) => item.document_type === "payment_receipt" && factOf(item.research, "Amount paid"),
  );
  const awaitingFee = evidence.filter(
    (item) => item.research?.needs_fee && !feeFrom[item.document_id],
  );
  const decided = new Set([...Object.values(feeFrom), ...unpaired]);
  const pending = receipts.filter((item) => !decided.has(item.document_id)).pop() ?? null;
  const pendingId = pending?.document_id ?? "";
  const plainly =
    pending !== null &&
    awaitingFee.length === 1 &&
    sameOrganisation(factOf(pending.research, "Paid to"), factOf(awaitingFee[0].research, "Issuer"))
      ? awaitingFee[0].document_id
      : "";

  /* A certificate's new finding in place of the old one, and the form moved with it
     unless the student has chosen a category since. */
  const showFinding = useCallback(
    (certificateId: string, again: ResearchAgain) => {
      setEvidence((prior) =>
        prior.map((item) =>
          item.document_id === certificateId
            ? {
                ...item,
                research: again.research,
                suggested_categories: again.suggested_categories ?? item.suggested_categories,
              }
            : item,
        ),
      );
      const auto = autoPick.current;
      if (
        auto &&
        auto.documentId === certificateId &&
        achievementNow.current.category === auto.category
      ) {
        const next = startingClaim(again.research, again.suggested_categories);
        if (next.category) {
          autoPick.current = { documentId: certificateId, category: next.category };
          setAchievement((prior) => ({ ...prior, ...next }));
        }
      }
    },
    [achievementNow],
  );

  /* The plain pairing, made as soon as it exists. Recorded only once the server has
     answered, and an answer that arrives after the packet changed is dropped. */
  useEffect(() => {
    if (!plainly || !pendingId) return;
    let dropped = false;
    researchAgain(plainly, undefined, pendingId)
      .then((again) => {
        if (dropped) return;
        setFeeFrom((prior) => ({ ...prior, [plainly]: pendingId }));
        showFinding(plainly, again);
      })
      .catch((cause: unknown) => {
        if (dropped) return;
        // Not offered again by itself: a request that failed once would only repeat.
        setUnpaired((prior) => [...prior, pendingId]);
        setError(
          cause instanceof ApiError ? cause.message : "That receipt could not be read just now.",
        );
      });
    return () => {
      dropped = true;
    };
  }, [plainly, pendingId, showFinding]);

  /* The student's answer to "which certificate did this receipt pay for?". */
  async function payWith(certificateId: string, receiptId: string): Promise<void> {
    // Recorded at once, so a second click while the server answers cannot pair the
    // same receipt twice.
    setFeeFrom((prior) => ({ ...prior, [certificateId]: receiptId }));
    try {
      showFinding(certificateId, await researchAgain(certificateId, undefined, receiptId));
    } catch (cause) {
      setFeeFrom((prior) => withoutKeys(prior, [certificateId]));
      setError(
        cause instanceof ApiError ? cause.message : "That receipt could not be read just now.",
      );
    }
  }

  /* A pairing ends with either file. A removed receipt takes its amount with it, so
     the certificate it paid for is worked out again without it; a removed
     certificate frees its receipt for the next one. */
  function unpair(removed: Set<string>): void {
    const ended = Object.entries(feeFrom).filter(
      ([certificateId, receiptId]) => removed.has(certificateId) || removed.has(receiptId),
    );
    if (ended.length === 0) return;
    setFeeFrom((prior) => withoutKeys(prior, ended.map(([certificateId]) => certificateId)));
    for (const [certificateId] of ended) {
      if (removed.has(certificateId)) continue;
      researchAgain(certificateId)
        .then((again) => showFinding(certificateId, again))
        .catch(() => {
          /* 404 after a restart: the finding keeps the fee until the file is read again. */
        });
    }
  }

  /* A receipt uploaded on the card of the certificate it paid for. Read like any
     file and held with the packet; the student has said which certificate it is
     for, so nothing is asked. A file that is not a receipt with an amount on it is
     not held: it was uploaded for its amount, and it has none to give. */
  async function addReceipt(certificateId: string, file: File): Promise<void> {
    try {
      const read = await extractDocument(file);
      if (read.document_type !== "payment_receipt" || !factOf(read.research, "Amount paid")) {
        setError(
          read.document_type === "payment_receipt" && read.research?.raises[0]
            ? read.research.raises[0]
            : "That file does not read as a payment receipt, so no fee was taken from it.",
        );
        return;
      }
      holdEvidence(read, file);
      setError(null);
      await payWith(certificateId, read.document_id);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "That file could not be read.");
    }
  }

  /* Every pairing forgotten, for a packet replaced as a whole. */
  function forgetPairings(): void {
    setFeeFrom({});
    setUnpaired([]);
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
    if (!result || result.gate?.can_apply === false) return;
    try {
      const body = {
        category: achievement.category,
        title: achievement.title || "Untitled nomination",
        description: achievement.description ?? "",
        /* `evidence` rides along in the payload so the reviewer sees the values
           that were read and the issuer link for each document, beside the page
           itself. Without it they get pages with no reading and no link. */
        payload: { ...result, evidence },
        identity,
        student_note: achievement.student_note ?? "",
        student_note_english: noteEnglish,
        student_note_claims: noteClaims,
        note_confirmed: noteConfirmed,
        not_checked: notCheckedList(notChecked),
      };
      const editing = editingId;
      const created = editing
        ? await updateNomination(editing, body)
        : await createNomination(body);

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

      const saved = editing
        ? editingHold
          ? "Added to your nomination on hold"
          : `Draft ${created.id} updated`
        : `Saved as draft ${created.id}`;
      const pages =
        files.length === 0
          ? ""
          : ` with ${files.length} ${editing ? "new " : ""}page(s) attached`;
      setNotice(
        failed.length === 0
          ? editingHold
            ? `${saved}${pages}. When everything asked for is there, send it back from "My nominations".`
            : `${saved}${pages}. Nothing has been submitted yet.`
          : `${saved}, but these could not be attached: ` +
              `${failed.join(", ")}. Attach them again before submitting.`,
      );
      if (editing) {
        handleResetCategory();
        setNoteEnglish("");
        setNoteClaims([]);
        setNoteConfirmed(false);
        setOpen(await readNomination(editing));
      }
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
    reasons: NotCheckedIn[] = [],
  ): Promise<void> {
    try {
      const moved = await actOnNomination(id, action, "", reuseNote, "", "", reasons);
      setNotice(moved.outcome);
      setReuseAsk(null);
      setCannotSend(null);
      setCheckAsk(null);
      await refreshMine();
      if (open?.id === id) setOpen(await readNomination(id));
    } catch (cause) {
      /* Not a fault to print. The server has stopped the submission to ask for
         something, and the interface's job is to collect it rather than to hand
         the student an error and no way forward. */
      const checking = needsVerification(cause);
      if (checking) {
        setError(null);
        setCheckAsk({ id, ...checking });
        return;
      }
      const asking = needsReuseNote(cause);
      if (asking) {
        setError(null);
        setCheckAsk(null);
        setReuseAsk({ id, ...asking });
        return;
      }
      const stopped = cannotApply(cause);
      if (stopped) {
        setError(null);
        setCannotSend({ id, ...stopped });
        return;
      }
      setError(cause instanceof ApiError ? cause.message : "That could not be done.");
    }
  }

  /* A draft back in the student's hands - reopened after the Committee returned
     it, or saved and not yet submitted - opened in the Prepare form. What the
     draft stored comes back: its category, title, description, note, the claim
     as the student left it (a level typed in, a course, an amount) and the
     readings of the pages it holds. A draft saved before 8 October 2026 stored
     neither the claim nor the description, and those are read again from the
     pages, exactly as on a first upload. What was saved is the student's and is
     never drafted or read over: it used to be, and a level typed in came back as
     whatever the pages suggested. */
  function editDraft(detail: NominationDetail): void {
    const payload = (detail.payload ?? {}) as Partial<PrepareResponse>;
    const held = payload.evidence ?? [];
    const note = payload.note;
    const description = payload.description ?? "";
    const first = held.find((item) => item.research?.pick);
    setEvidence(held);
    setFiles([]);
    forgetPairings();
    setAchievement({
      ...INITIAL_ACHIEVEMENT,
      ...startingClaim(first?.research, first?.suggested_categories),
      /* A draft saved before the claim was kept still holds a level typed in,
         kept for the decision to learn from: that much comes back too. */
      ...savedClaim(
        payload.claim ??
          (payload.typed_grade_up
            ? {
                grade_up_route: payload.typed_grade_up.route,
                grade_up_level: payload.typed_grade_up.level,
              }
            : undefined),
      ),
      category: detail.category,
      title: detail.title,
      description,
      student_note: note?.original ?? note?.text ?? "",
    });
    setTitleEdited(true);
    setDescriptionEdited(description.trim() !== "");
    setNoteEnglish(note?.text ?? "");
    setNoteClaims(note?.claims ?? []);
    setNoteConfirmed(Boolean(note?.text));
    setNotChecked(payload.not_checked ?? {});
    setResult(null);
    setEditingId(detail.id);
    setEditingHold(detail.stage === "on_hold");
    setCannotSend(null);
    setNotice(null);
    setError(null);
    setTab("prepare");
  }

  async function openOne(id: string): Promise<void> {
    try {
      setOpen(await readNomination(id));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not open that.");
    }
  }

  function handleSelectCategory(cat: string) {
    if (cat === achievement.category) return;
    setNotice(null);
    setStartRead("");
    setAchievement({
      ...INITIAL_ACHIEVEMENT,
      category: cat,
    });
    setResult(null);
    /* From the start page, a file just read there comes along: nothing is saved
       yet, so there is no draft to keep it apart from. Anywhere else a draft's
       category is fixed when it is created, so another category is a new draft,
       not an edit of this one. */
    if (!achievement.category) return;
    setEditingId(null);
    setEvidence([]);
    setFiles([]);
    setNotChecked({});
    forgetPairings();
  }

  /* The published bars this claim misses, standing and claim together, as the
     server read them on the last prepare. Save stays off while there are any. */
  const stoppedBy: SubmissionGate | null =
    result?.gate && !result.gate.can_apply ? result.gate : null;
  /* A caution the claim adds that the standing banner above does not already say -
     more than three days asked for an exam, an organisation without 80G. */
  const claimCaution =
    result?.gate?.cautions.find(
      (caution) =>
        !(gates[achievement.category]?.cautions ?? []).some((shown) => shown.code === caution.code),
    ) ?? null;

  function handleResetCategory() {
    setStartRead("");
    setEditingId(null);
    setEditingHold(false);
    setEvidence([]);
    setFiles([]);
    setNotChecked({});
    setExtraDraft("");
    forgetPairings();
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

      {/* The nudge. A reviewer put a nomination on hold because something is
          missing; the student is told what, and by when, wherever they are in the
          portal - it is the one thing on it with a deadline. Once the deadline has
          passed there is nothing left to add, so that is said once, in a box over
          the page, rather than here on every page from then on. */}
      {mine
        .filter((item) => item.stage === "on_hold" && item.hold && !item.hold.ended)
        .map((item) => (
          <div key={`nudge-${item.id}`} className="nudge" role="status">
            <p className="nudge__title">
              {`Your Head of Department needs more before deciding "${item.title}".`}
            </p>
            <p className="nudge__asked">{item.hold!.asked}</p>
            <span className="nudge__when">
              {`Add it and send it back by ${item.hold!.until_label} - ${
                item.hold!.days_left < 1 ? "less than a day left" : `${Math.floor(item.hold!.days_left)} days left`
              }.`}
            </span>
            {open?.id !== item.id && (
              <div className="actions">
                <button
                  className="button button--primary"
                  type="button"
                  onClick={() => {
                    setTab("mine");
                    void openOne(item.id);
                  }}
                >
                  Open it
                </button>
              </div>
            )}
          </div>
        ))}

      {tab === "prepare" ? (
        !achievement.category ? (
          <StudentStartHub
            identity={identity}
            onSelectCategory={handleSelectCategory}
            onUploadDocument={handleSmartStartUpload}
            onOpenAllCategories={() => setIsCatModalOpen(true)}
            isUploading={isStartingUpload}
            categoryCount={categories.length}
            gates={gates}
          />
        ) : (
          <>
            {/* No tally of eligible / more input / not yet eligible beside it. It
                counted every category while the student was already inside one,
                and the author found it of no use (7 October 2026); which
                categories are open is shown where one is chosen. */}
            <CategoryHeader
              categories={categories}
              selectedCategory={achievement.category}
              onBack={handleResetCategory}
            />

            <GateNotice
              gate={gates[achievement.category]}
              onProfile={onProfileOpen}
              onChooseCategory={() => setIsCatModalOpen(true)}
            />

            {editingId && (
              <p className="notice notice--unknown notice--gap">
                {editingHold
                  ? "Adding what your Head of Department asked for. Pages already there stay unless you remove them; saving keeps it on hold, and you send it back from My nominations."
                  : `Editing draft ${editingId}. Pages it already holds stay with it unless you remove them here; saving replaces the draft and submits nothing.`}{" "}
                <button className="linkish" type="button" onClick={handleResetCategory}>
                  Stop editing
                </button>
              </p>
            )}

            <div className="grid">
              <div className="stack">

            <section className="panel">
              <header className="panel__head">
                <h2 className="panel__title">What are you claiming?</h2>
              </header>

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
                maxLength={MAX_DESCRIPTION_CHARS}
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
                Your reviewers use it to find the matching course. The Committee decides the
                course.
              </span>
            </label>

            <StandingLine profile={profile} onEdit={onProfileOpen} />
          </section>

            {/* Automatic Document Intelligence settles the achievement type and tier */}
            {result && isGradeUp && (
              <GradeUpBranch
                achievement={claim}
                detected={detectedAchievement}
                /* The extra row is not the achievement's own proof, so it alone does
                   not turn "upload a document" into "choose it". */
                hasDocument={evidence.some((item) => item.attached_for !== OTHER_DOCUMENT)}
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
            {pending && awaitingFee.length > 0 && !plainly && (
              <section className="panel">
                <header className="panel__head">
                  <h2 className="panel__title">Which certificate did this receipt pay for?</h2>
                </header>
                <p className="fineprint">
                  {factOf(pending.research, "Paid to")
                    ? `Your receipt shows ${factOf(pending.research, "Amount paid")} paid to ${factOf(pending.research, "Paid to")}. `
                    : `Your receipt shows ${factOf(pending.research, "Amount paid")} paid. `}
                  The amount becomes that certificate&rsquo;s exam fee.
                </p>
                <div className="actions">
                  {awaitingFee.map((item) => (
                    <button
                      key={item.document_id}
                      className="button"
                      type="button"
                      onClick={() => void payWith(item.document_id, pending.document_id)}
                    >
                      {item.research?.headline || documentTypeLabel(item.document_type)}
                    </button>
                  ))}
                  <button
                    className="button button--quiet"
                    type="button"
                    onClick={() => setUnpaired((prior) => [...prior, pending.document_id])}
                  >
                    None of these
                  </button>
                </div>
              </section>
            )}
            {/* Beside the claim rather than under the evidence. The note is about
                the documents - which page, which minute, which client - and it is
                written by a person for a person. */}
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

          </div>

          <div className="stack">
            {result && (
              <RecordEvidence
                stated={result.packet.stated_on_record}
                pending={result.packet.pending}
              />
            )}
            {/* The checklist sits directly above what was read from each file:
                what the packet needs, then what it holds. */}
            {result && (
              <DocumentPacket
                packet={result.packet}
                onAttach={attachToRow}
                onDetach={detachRow}
                attachments={attachments}
                extra={{ label: extraLabel, onLabel: setExtraLabel }}
              />
            )}
            {result && (
              <Evidence
                results={evidence}
                labels={rowLabels}
                currentCategory={achievement.category}
                onCategoryChosen={(category, research) =>
                  setAchievement((prior) => ({
                    ...prior,
                    ...(research?.pick?.category === category
                      ? startingClaim(research, undefined)
                      : { category }),
                  }))
                }
                onCleared={() => {
                  setEvidence([]);
                  setFiles([]);
                  setNotChecked({});
                  forgetPairings();
                }}
                onLink={giveLink}
                onReceipt={addReceipt}
                notChecked={notChecked}
                onReason={giveReason}
                pageOf={pageOf}
              />
            )}
            {/* No suggested courses here. They are ranked for the reviewers, who
                see them on their desk; on this screen they were a list of guesses
                beside a course the student had already chosen, and the author found them
                of little use (26 September 2026). */}
            {/* The criteria ledger is not here, and that is deliberate. The
                University publishes the criteria as its own document, so a student
                reading this screen already has them; reproducing the thresholds
                row by row put the rulebook between them and the three things they
                came to do - attach evidence, see the suggested courses, submit.
                "What can I claim" is answered where a category is chosen, which
                marks the categories this student's standing cannot apply under.

                The reviewer portal keeps the ledger. Checking a claim against the
                published criteria is the Standing Committee's actual job, and
                theirs is the screen where the thresholds belong. */}
          </div>
        </div>

        {/* The one action on this screen, in view wherever the student has
            scrolled to: it used to sit under the last panel on the right. */}
        <div className="savebar">
          {stoppedBy ? (
            /* Why Save cannot be pressed, beside it: the first published bar this
               claim misses, with the rest a click away. It covers what the claim
               adds as well as the standing - a revenue amount under the lowest
               slab is said here, not in a banner that jumps as they type. */
            <p
              className={`savebar__hint ${stoppedBy.is_closed ? "savebar__hint--gap" : "savebar__hint--unknown"}`}
              role="status"
            >
              {stoppedBy.reasons[0]?.text}{" "}
              {stoppedBy.reasons.length > 1 ? (
                <button className="linkish" type="button" onClick={() => setWhyOpen(true)}>
                  See all {stoppedBy.reasons.length}
                </button>
              ) : (
                stoppedBy.reasons[0]?.where === "profile" && (
                  <button className="linkish" type="button" onClick={onProfileOpen}>
                    Open your profile
                  </button>
                )
              )}
            </p>
          ) : (
            <p className={`savebar__hint ${claimCaution && noteConfirmed ? "savebar__hint--unknown" : ""}`}>
              {!noteConfirmed
                ? "Write your note and confirm its English version, then you can save."
                : claimCaution
                  ? claimCaution.text
                  : "Saving does not submit. You confirm and submit from My nominations."}
            </p>
          )}
          <button
            className="button button--primary"
            type="button"
            onClick={saveDraft}
            disabled={!result || !noteConfirmed || Boolean(stoppedBy)}
          >
            {editingId ? "Save changes to the draft" : "Save as draft"}
          </button>
        </div>

        <Overlay
          open={whyOpen && Boolean(stoppedBy)}
          onClose={() => setWhyOpen(false)}
          title={stoppedBy?.is_closed ? "Why you can’t apply" : "What your profile still needs"}
          size="sm"
          footer={
            <>
              {stoppedBy?.reasons.some((reason) => reason.where === "profile") && (
                <button
                  className="button"
                  type="button"
                  onClick={() => {
                    setWhyOpen(false);
                    onProfileOpen();
                  }}
                >
                  Open your profile
                </button>
              )}
              <button className="button button--primary" type="button" onClick={() => setWhyOpen(false)}>
                Close
              </button>
            </>
          }
        >
          <ul className="gate__list">
            {stoppedBy?.reasons.map((reason) => (
              <li key={reason.code}>{reason.text}</li>
            ))}
          </ul>
        </Overlay>
        </>
        )
      ) : (
        <div className="grid grid--list">
          <section className="panel pane-sticky">
            <header className="panel__head">
              <h2 className="panel__title">My nominations</h2>
            </header>
            {mine.filter((item) => item.stage !== "draft").length > 1 && (
              <ShareBar
                label="Where your nominations stand"
                segments={OUTCOME_SEGMENTS}
                values={outcomeCounts(mine.map((item) => item.stage))}
                showEmpty={false}
                compact
              />
            )}
            {mine.length === 0 && <p className="readout__empty">Nothing saved yet.</p>}
            <ul className="queue">
              {mine.map((item) => (
                <li key={item.id}>
                  <button className="queue__row" type="button" onClick={() => openOne(item.id)}>
                    <span className="queue__title">{item.title}</span>
                    <StageBadge stage={item.stage} label={item.stage_label} />
                    {item.hold && (
                      <span className={`chip ${item.hold.ended ? "chip--gap" : "chip--unknown"}`}>
                        {item.hold.ended ? "Time to add has ended" : `Add by ${item.hold.until_label}`}
                      </span>
                    )}
                    <span className="queue__meta">{whenMoment(item.updated_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>

          <div className="stack">
            {open ? (
              /* Two halves: where it stands and what to do on one side, the pages
                 it holds on the other - not one long column beside a short list. */
              <div className="grid">
              <div className="stack">
              <JourneyStepper stage={open.stage} stageLabel={open.stage_label} history={open.history} />

              <section className="panel">
                <header className="panel__head">
                  <h2 className="panel__title">{open.title}</h2>
                  <StageBadge stage={open.stage} label={open.stage_label} />
                </header>
                {/* Where it is on the Committee's side - a Head of Department in a
                    domain, their own, or waiting for room - never who. */}
                {open.routing?.note && open.stage === "committee_review" && (
                  <p className="fineprint">{open.routing.note}</p>
                )}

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

                {open.stage === "on_hold" && open.hold && (
                  <div className={`nudge ${open.hold.ended ? "nudge--ended" : ""}`}>
                    <p className="nudge__title">
                      {open.hold.ended ? "The time to add has ended." : "What to add:"}
                    </p>
                    <p className="nudge__asked">{open.hold.asked}</p>
                    <span className="nudge__when">
                      {open.hold.ended
                        ? `It ended on ${open.hold.until_label}. Your Head of Department will decide what happens next.`
                        : `By ${open.hold.until_label}. Add the pages, then send it back - it goes straight to the same Head of Department.`}
                    </span>
                  </div>
                )}

                <div className="actions">
                  {open.stage === "on_hold" && open.hold && !open.hold.ended && (
                    <button className="button" type="button" onClick={() => editDraft(open)}>
                      Add what was asked
                    </button>
                  )}
                  {open.available_actions.includes("submit") && (
                    <button
                      className="button button--primary"
                      type="button"
                      onClick={() => act(open.id, "submit")}
                    >
                      {open.stage === "on_hold" ? "Send it back to your Head of Department" : "Confirm and submit"}
                    </button>
                  )}
                  {open.stage === "draft" && (
                    <button className="button" type="button" onClick={() => editDraft(open)}>
                      Edit this draft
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
                      {open.stage === "accepted" || open.stage === "rejected"
                        ? "This nomination has been decided. Nothing more for you to do on it."
                        : open.stage === "on_hold"
                          ? "Your Head of Department will decide what happens next."
                          : "Nothing for you to do here while it is with a reviewer."}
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

                {/* The send was stopped for documents the issuer's site could check
                    and nobody has: each is verified or given a reason here, and the
                    send goes again from the same box. */}
                {checkAsk?.id === open.id && (
                  <SendCheck
                    ask={checkAsk}
                    readings={(open.payload as Partial<PrepareResponse> | undefined)?.evidence ?? []}
                    onVerify={async (documentId, url) => {
                      await checkHeldPage(open.id, documentId, url);
                      setOpen(await readNomination(open.id));
                    }}
                    onSend={(reasons) => act(open.id, "submit", "", reasons)}
                    onCancel={() => setCheckAsk(null)}
                  />
                )}

                {/* The send was stopped: the draft misses a published bar. Said in
                    place, with the way on, rather than as an error. */}
                {/* Before they send it, the student sees what the reviewer will see
                    first: a label in a file saying an AI tool made it, a blank
                    photo. Remediation, in the reviewer's own words. */}
                <DocumentAlerts
                  readings={(open.payload as Partial<PrepareResponse> | undefined)?.evidence ?? []}
                />

                {cannotSend?.id === open.id && (
                  <div className="gate gate--closed" role="status">
                    <p className="gate__title">This can&rsquo;t be sent to a reviewer yet.</p>
                    <ul className="gate__list">
                      {cannotSend.reasons.map((reason) => (
                        <li key={reason.code}>{reason.text}</li>
                      ))}
                    </ul>
                    {/* The check reads what the draft was saved with, so a figure
                        corrected in the profile counts once the draft is opened
                        and saved again. */}
                    <p className="gate__after">
                      Put right what is listed, then open the draft and save it again.
                    </p>
                    <div className="gate__actions">
                      {(open.stage === "draft" || open.stage === "on_hold") && (
                        <button className="linkish" type="button" onClick={() => editDraft(open)}>
                          Open the draft
                        </button>
                      )}
                      {cannotSend.reasons.some((reason) => reason.where === "profile") && (
                        <button className="linkish" type="button" onClick={onProfileOpen}>
                          Your profile
                        </button>
                      )}
                    </div>
                  </div>
                )}

                <History entries={open.history} />
              </section>

              {/* No "Whose documents these are" on the student's screen: they know
                  whose pages they uploaded, and the author found it of no use here
                  (7 October 2026). Each page's card under Documents still says
                  whether its name is the one on the nomination, and the reviewers
                  keep the full comparison in "What was read". */}
              </div>

              <div className="stack">
              <EvidenceViewer
                key={`student-evidence-${open.id}`}
                nominationId={open.id}
                readings={(open.payload as any)?.evidence ?? []}
                studentIdentity={open.identity}
              />

              {/* Under the documents it is about (the author's ask, 7 October 2026).
                  Shown to the student too, and shown before they submit rather
                  than raised at them afterwards. Knowing a certificate is already
                  carrying a nomination is something to act on; learning it from a
                  return three weeks later is not (design rules §2, rule 7). */}
              <PriorClaims
                claims={open.prior_claims}
                readings={(open.payload as Partial<PrepareResponse> | undefined)?.evidence ?? []}
              />
              </div>
              </div>
            ) : (
              <section className="panel">
                <p className="readout__empty">Choose a nomination to see its history.</p>
              </section>
            )}
          </div>
        </div>
      )}

      <CategoryPicker
        categories={categories}
        selectedCategory={achievement.category}
        gates={gates}
        open={isCatModalOpen}
        onClose={() => setIsCatModalOpen(false)}
        onSelectCategory={handleSelectCategory}
        read={startRead}
      />

      {/* A hold whose deadline has passed, said once: at the first sign-in that
          finds it. The nomination itself still says so under My nominations. */}
      <Overlay
        open={endedHolds.length > 0}
        onClose={() => setEndedHolds([])}
        title="The time to add has ended"
        size="sm"
        footer={
          <button className="button button--primary" type="button" onClick={() => setEndedHolds([])}>
            OK
          </button>
        }
      >
        {endedHolds.map((item) => (
          <p className="lede" key={item.id}>
            {`The time to add to "${item.title}" ended on ${item.hold?.until_label}.`}
          </p>
        ))}
        <p className="lede">Your Head of Department will decide what happens next.</p>
      </Overlay>

      {/* The student's own record: who they are, and the standing every rule
          reads. It opens from their name in the top bar, the way a profile does
          in any app, rather than sitting in the middle of the claim form. */}
      <Overlay
        open={profileOpen}
        onClose={onProfileClose}
        kind="drawer"
        size="md"
        title={identity.full_name || (identity.is_supplied ? identity.display_name : "Your profile")}
        subtitle={identity.programme || undefined}
        footer={
          <>
            <button className="button" type="button" onClick={onSignOut}>
              Sign out
            </button>
            <button className="button button--primary" type="button" onClick={onProfileClose}>
              Done
            </button>
          </>
        }
      >
        <dl className="facts">
          <div>
            <dt>Registration number</dt>
            <dd>{identity.registration_number || subjectId}</dd>
          </div>
          {identity.school && (
            <div>
              <dt>School</dt>
              <dd>{identity.school}</dd>
            </div>
          )}
          {identity.email && (
            <div>
              <dt>Email</dt>
              <dd>{identity.email}</dd>
            </div>
          )}
        </dl>
        <h3 className="profile__heading">Your standing</h3>
        <p className="fineprint profile__why">
          Every benefit checks some of these. They are filled from your record where
          one is held; the Head of Department confirms them against UMS before
          deciding.
        </p>
        <ProfileForm profile={profile} onChange={setProfile} />
      </Overlay>
    </div>
  );
}

/* The standing the rules are reading, in one line under the claim, with the way
   to change it. The fields themselves live in the profile box. */
function StandingLine({ profile, onEdit }: { profile: ProfileIn; onEdit: () => void }) {
  const shown = (value: unknown, suffix = "") =>
    value === null || value === undefined || value === "" ? "not given" : `${value}${suffix}`;
  return (
    <div className="standing">
      <span className="standing__label">Your standing</span>
      <span className="standing__facts">
        <span>CGPA {shown(profile.cgpa)}</span>
        <span>Attendance {shown(profile.attendance_excluding_bonus, "%")}</span>
        <span>Year {shown(profile.year_of_study)}</span>
        <span>Backlogs {shown(profile.active_backlogs)}</span>
      </span>
      <button className="linkish standing__edit" type="button" onClick={onEdit}>
        Change
      </button>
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
 * until a student was shown a benefit the University does not offer.
 *
 * The route and level arrive with the research finding (src/research/levels.py),
 * read off the uploaded page on the server; the student confirms or changes them
 * rather than being asked from scratch. Where the table has nothing that fits,
 * the student types it (GradeUpChoice.tsx) and the Committee decides.
 */
function GradeUpBranch({
  achievement,
  detected,
  hasDocument,
  onChange,
}: {
  achievement: AchievementIn;
  detected: DetectedGradeUp | null;
  /* A document is uploaded but did not say which achievement it is. */
  hasDocument: boolean;
  onChange: (next: AchievementIn) => void;
}) {
  const [routes, setRoutes] = useState<GradeUpRoute[]>([]);
  const [learned, setLearned] = useState<Record<string, LearnedLevel[]>>({});
  const [picking, setPicking] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetchGradeUpRoutes(controller.signal)
      .then((body) => setRoutes(body.routes))
      .catch(() => undefined);
    /* Words the Committee accepted before. Optional: without them the list is the
       table's levels and "Other - type it", which is all a first student needs. */
    fetchGradeUpLearned(controller.signal)
      .then((body) => setLearned(body.learned))
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  /* The route the claim is evaluated on: the student's, else the one read. */
  const route = achievement.grade_up_route || detected?.route || "";
  const levelsOf = (value: string) => routes.find((item) => item.value === value)?.levels ?? [];
  const asks = route === OTHER_ROUTE || levelsOf(route).length > 0;
  const setLevel = (level: string) =>
    onChange({ ...achievement, grade_up_route: route, grade_up_level: level });

  /* Both questions together: the type, then its level - or, for an achievement
     none of the nine fits, the student's own words for it. */
  const choices = (
    <div className="manual-override-box">
      <RouteChoice
        routes={routes}
        value={route}
        onChange={(next) => onChange({ ...achievement, grade_up_route: next, grade_up_level: "" })}
      />
      {asks && (
        <LevelChoice
          label={route === OTHER_ROUTE ? "What the achievement is" : "Level"}
          levels={levelsOf(route)}
          learned={learned[route] ?? []}
          value={achievement.grade_up_level ?? ""}
          describing={route === OTHER_ROUTE}
          onChange={setLevel}
        />
      )}
    </div>
  );

  // If detected, render the zero-manual-input AI confirmation card
  if (detected) {
    /* A level the document printed is shown as read. Anything else - none printed,
       or one the student changed - stays a choice in the card, never filled in with
       a guess that reads as something the page said. */
    const level = achievement.grade_up_level || detected.level;
    const readOff = detected.level !== "" && level === detected.level;
    const outsideTable = level !== "" && routes.length > 0 && !levelsOf(route).includes(level);
    /* Once the student changes the type, it is theirs, not the page's. */
    const typeRead = route === detected.route;
    return (
      <section className="panel auto-intel-panel">
        <header className="panel__head">
          <h2 className="panel__title">Your achievement</h2>
          <span className="auto-intel-pill">
            {typeRead ? "✓ Read from your document" : "Chosen by you"}
          </span>
        </header>

        <div className="auto-intel-grid">
          <div className="auto-intel-item">
            <span className="auto-intel-item__label">Achievement type</span>
            <strong className="auto-intel-item__val">{routeLabel(routes, route)}</strong>
          </div>

          <div className="auto-intel-item">
            <span className="auto-intel-item__label">
              {route === OTHER_ROUTE ? "What it is" : "Recognised level"}
            </span>
            {readOff || picking || !asks ? (
              <>
                <strong
                  className={
                    level
                      ? "auto-intel-item__val auto-intel-item__val--highlight"
                      : "auto-intel-item__val"
                  }
                >
                  {level || "Not stated"}
                </strong>
                {outsideTable && <NotInTableNote />}
              </>
            ) : (
              <LevelChoice
                levels={levelsOf(route)}
                learned={learned[route] ?? []}
                value={achievement.grade_up_level ?? ""}
                describing={route === OTHER_ROUTE}
                onChange={setLevel}
              />
            )}
          </div>
        </div>

        <div className="auto-intel-footer">
          <span className="auto-intel-source">
            {typeRead ? (
              <>
                Read from <strong>your document</strong>
              </>
            ) : (
              "You changed what was read"
            )}
            {level ? "" : " · pick or type the level above"}
          </span>
          <button
            type="button"
            className="cat-repick-link"
            onClick={() => setPicking(!picking)}
          >
            {picking ? "Done ✓" : "Change it ✎"}
          </button>
        </div>

        {picking && choices}
      </section>
    );
  }

  /* A document is here, but nothing on it placed the achievement: ask, rather than
     keep saying "upload a document" under the one just uploaded. */
  if (hasDocument) {
    return (
      <section className="panel auto-intel-panel">
        <header className="panel__head">
          <h2 className="panel__title">Your achievement</h2>
        </header>
        <p className="field__note">
          Your document does not show which of these it is, so choose it here. If none
          fits, choose “Something else” and describe it.
        </p>
        {choices}
      </section>
    );
  }

  // If no document uploaded yet, render active AI waiting state instead of manual interrogation
  return (
    <section className="panel auto-intel-panel">
      <div className="auto-intel-empty-state">
        <div className="auto-intel-empty-state__icon">⚡</div>
        <div className="auto-intel-empty-state__content">
          <strong>Upload a document to fill this in</strong>
          <p>
            Upload your certificate, admit card, research publication or patent in the checklist below.
            We read the type of achievement and its level from it, so you don't have to type them.
          </p>
          <button
            type="button"
            className="cat-repick-link"
            style={{ marginTop: "4px", textAlign: "left" }}
            onClick={() => setPicking(!picking)}
          >
            {picking ? "Hide ▴" : "Or choose them yourself ▾"}
          </button>
        </div>
      </div>

      {picking && choices}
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
