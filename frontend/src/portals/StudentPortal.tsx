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
  fetchCategories,
  listNominations,
  prepare,
  readNomination,
} from "../api/client";
import type {
  AchievementIn,
  CategoryOption,
  DocumentRequirement,
  ExtractionResult,
  Identity,
  NominationDetail,
  NominationSummary,
  PrepareResponse,
  ProfileIn,
} from "../api/types";
import { EMPTY_IDENTITY } from "../api/types";
import { Tally } from "../components/Ledger";
import { CourseMapping, DocumentPacket } from "../components/Panels";
import { ProfileForm } from "../components/ProfileForm";
import { changed, useLatest, usePoll } from "../usePoll";
import { Evidence } from "./Evidence";
import { History, StageBadge } from "./Shared";

const RPL = "recognition_of_prior_learning";
const DEBOUNCE_MS = 220;

const INITIAL_PROFILE: ProfileIn = {
  cgpa: 8.42,
  attendance_excluding_bonus: 88.0,
  attendance_excluding_bonus_and_duty_leave: 84.0,
  year_of_study: 3,
  programme_duration_years: 4,
  current_term_number: 6,
  active_backlogs: 0,
  has_indiscipline_record: false,
};

const INITIAL_ACHIEVEMENT: AchievementIn = {
  category: "nptel_mooc",
  title: "Introduction to Machine Learning",
  description:
    "Twelve-week NPTEL course covering supervised learning, model evaluation and clustering, with a proctored end-of-course examination.",
  seeks_full_course_equivalence: true,
};

type Tab = "prepare" | "mine";

export function StudentPortal({
  subjectId,
  example,
}: {
  subjectId: string;
  /* The server's worked example for this handle. Seeds the form so a
     demonstration does not open on somebody typing their own name; every field
     stays editable, because in production the student is still the source. */
  example?: Identity;
}) {
  const [tab, setTab] = useState<Tab>("prepare");
  const [profile, setProfile] = useState<ProfileIn>(INITIAL_PROFILE);
  const [achievement, setAchievement] = useState<AchievementIn>(INITIAL_ACHIEVEMENT);
  const [categories, setCategories] = useState<CategoryOption[]>([]);
  const [result, setResult] = useState<PrepareResponse | null>(null);
  const [evidence, setEvidence] = useState<ExtractionResult[]>([]);
  /* The files themselves, held between reading them and saving the draft.
     Reading happens first and fills the form in; only saving produces a
     nomination id to hold the bytes against. Without this the reviewer opens the
     nomination and finds no pages, which is the one thing this portal exists to
     put in front of them. */
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [mine, setMine] = useState<NominationSummary[]>([]);
  const [open, setOpen] = useState<NominationDetail | null>(null);
  /* Carried across nominations within a session: a student filling their second
     one should not retype their own name and registration number. */
  const [identity, setIdentity] = useState<Identity>(example ?? EMPTY_IDENTITY);

  const inFlight = useRef<AbortController | null>(null);
  const isRpl = achievement.category === RPL;

  useEffect(() => {
    const controller = new AbortController();
    fetchCategories(controller.signal)
      .then((body) => setCategories(body.documented))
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

  /* Document codes Stage A recognised, so the packet reflects what is attached
     rather than what was ticked by hand. */
  const suppliedCodes = useMemo(
    () =>
      Array.from(
        new Set(
          evidence
            .filter((item) => item.document_type && item.document_type !== "unrecognised")
            .map((item) => item.document_type.toUpperCase()),
        ),
      ),
    [evidence],
  );

  const run = useCallback(
    async (body: { profile: ProfileIn; achievement: AchievementIn; codes: string[] }) => {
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
    const timer = window.setTimeout(
      () => run({ profile, achievement, codes: suppliedCodes }),
      DEBOUNCE_MS,
    );
    return () => window.clearTimeout(timer);
  }, [profile, achievement, suppliedCodes, run]);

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
      });

      /* Then the pages. Attached one at a time and reported rather than thrown:
         a draft that saved but whose third file was rejected is still a saved
         draft, and telling the student which one failed is more use than losing
         the lot. */
      const failed: string[] = [];
      for (const file of files) {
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

  async function act(id: string, action: "submit" | "reopen"): Promise<void> {
    try {
      const moved = await actOnNomination(id, action);
      setNotice(moved.outcome);
      await refreshMine();
      if (open?.id === id) setOpen(await readNomination(id));
    } catch (cause) {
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
        <div className="grid">
          <div className="stack">

          <section className="panel">
            <header className="panel__head">
              <h2 className="panel__title">What are you claiming?</h2>
            </header>

            <label className="field">
              <span className="field__label">Category</span>
              <select
                className="field__input"
                value={achievement.category}
                onChange={(event) =>
                  setAchievement({ ...achievement, category: event.target.value })
                }
              >
                {categories.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>

            {isRpl && <RplBranch achievement={achievement} onChange={setAchievement} />}

            <label className="field">
              <span className="field__label">Title</span>
              <input
                className="field__input"
                value={achievement.title ?? ""}
                onChange={(event) =>
                  setAchievement({ ...achievement, title: event.target.value })
                }
              />
            </label>

            <label className="field">
              <span className="field__label">Description</span>
              <textarea
                className="field__input field__input--area"
                rows={4}
                value={achievement.description ?? ""}
                onChange={(event) =>
                  setAchievement({ ...achievement, description: event.target.value })
                }
              />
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
            {result && (
              <Evidence
                results={evidence}
                needed={result.packet.missing.filter((item) => item.is_upload)}
                currentCategory={achievement.category}
                onCategoryChosen={(category) =>
                  setAchievement((prior) => ({ ...prior, category }))
                }
                onExtracted={(item, file) => {
                  setEvidence((prior) => [...prior, item]);
                  setFiles((prior) => [...prior, file]);
                }}
                onCleared={() => {
                  setEvidence([]);
                  setFiles([]);
                }}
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
            {result && <DocumentPacket packet={result.packet} />}
            {result && <CourseMapping mapping={result.mapping} />}

            <button
              className="button button--primary"
              type="button"
              onClick={saveDraft}
              disabled={!result}
            >
              Save as draft
            </button>
            <p className="fineprint">
              Saving does not submit. You confirm and submit from “My nominations”.
            </p>
          </div>
        </div>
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
                    <span className="queue__meta">{item.updated_at.replace("T", " ")}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>

          <div className="stack">
            {open ? (
              <section className="panel">
                <header className="panel__head">
                  <h2 className="panel__title">{open.title}</h2>
                  <StageBadge stage={open.stage} label={open.stage_label} />
                </header>

                {open.reason && (
                  <div className="notice notice--unknown">
                    <strong>What to change:</strong> {open.reason}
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

                <History entries={open.history} />
              </section>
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

/* The RPL question that changes the whole packet. Asked before anything else,
   because the answer decides whether there is a document to ask for at all. */
function RplBranch({
  achievement,
  onChange,
}: {
  achievement: AchievementIn;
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

      <label className="field">
        <span className="field__label">Course you want the exemption in</span>
        <input
          className="field__input"
          value={achievement.claimed_course_code ?? ""}
          placeholder="Course code"
          onChange={(event) =>
            onChange({ ...achievement, claimed_course_code: event.target.value })
          }
        />
        <span className="field__note">
          The exemption is granted in one course only, and approval still requires B+
          in the RPL examination.
        </span>
      </label>
    </div>
  );
}

/* What the student states, and what nobody can supply yet. Kept apart from the
   document packet because neither is a file, and neither is a gap. */
function RecordEvidence({
  stated,
  pending,
}: {
  stated: DocumentRequirement[];
  pending: DocumentRequirement[];
}) {
  if (stated.length === 0 && pending.length === 0) return null;
  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">From your record</h2>
      </header>

      {stated.length > 0 && (
        <>
          <p className="fineprint">
            You state these; the Standing Committee confirms them against UMS. This
            system does not read UMS and does not treat a stated value as verified.
          </p>
          <ul className="reqlist">
            {stated.map((item) => (
              <li key={item.code}>
                <span className="reqlist__label">{item.label}</span>
                {item.note && <span className="reqlist__note">{item.note}</span>}
              </li>
            ))}
          </ul>
        </>
      )}

      {pending.length > 0 && (
        <>
          <p className="fineprint">Cannot be supplied yet. Not counted as missing.</p>
          <ul className="reqlist reqlist--pending">
            {pending.map((item) => (
              <li key={item.code}>
                <span className="reqlist__label">{item.label}</span>
                {item.note && <span className="reqlist__note">{item.note}</span>}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
