# Design rules

The constraints this system is built to. Code comments cite these as **design rules §N**,
so the numbering here is stable — sections are never renumbered, only extended.

Policy facts come from the *EDU Revolution Guide* (36 pages), which is the source of truth
for every threshold and every document requirement. Where the guide is silent, this document
says so rather than filling the gap.

---

## 1. The problem

EDU Revolution lets students convert achievements — certifications, internships, projects,
revenue generation, community service — into academic benefits: course equivalence, grade
upgradation, CA/MTT relaxation, attendance benefit, duty leave.

Three frictions suppress participation:

1. **Manual evidence review.** Every nomination arrives as a merged PDF — offer letters,
   certificates, stipend proofs, bank statements, ITRs, NGO certificates, geo-tagged
   photographs, undertaking forms — and the Standing Committee reads all of it by hand, per
   submission. The workload scales linearly with participation.
2. **Course mapping is an unaided judgement.** Benefits are granted in a "mapped course"
   decided case by case by the Head of School. No lookup table exists, so a student cannot
   predict the mapping before applying.
3. **Outcome uncertainty.** Two sequential approval stages — Standing Committee, then the
   Category Incharge for that category — with no published timeline, decisions final and
   binding, no appeal. Certain cost, uncertain reward, unknown timing.

   Heads of School and of Department sit **on** the Standing Committee, which `criteria.md`
   §1 records as constituted by the Head of School, so there is no separate head-level desk
   after it. There is one Category Incharge per nomination category, and an Incharge session
   is scoped to the single category it holds. Confirmed by the supervising faculty on
   2026-09-01; the earlier three-stage reading came from the guide's prose.

   **Who on the Committee reads it (2026-09-23).** The faculty added that the Head of School
   does not handle nominations: Heads of Department hold the Committee's work. So a submitted
   nomination is routed to one Head of Department - see "Routing to a Head of Department"
   under §3. The Head of School still decides course mapping (item 2 above).

**The system prepares a nomination end to end. The student confirms and submits.** All
approval authority stays with the committee.

---

## 2. Hard rules

These are not preferences. Code that breaks one is wrong.

1. **The system never approves anything.** No auto-approval, no auto-rejection, no benefit
   granting.
2. **The system never issues a verdict on document authenticity.** It may flag an
   inconsistency for human review. It must never output "fake", "fraudulent", "forged", or
   any equivalent.
3. **The system never submits a nomination.** It drafts; a human confirms and submits.
4. **The system never writes to UMS or any institutional system.** Read-only at most.
5. **The system never collects, stores, or transmits UMS credentials.**
   *Changed 24 September 2026 by the supervising faculty, for deployment:* sign-in is
   to be connected to UMS in two ways, as LPU Live already is - a click from UMS that
   opens the portal signed in, and a sign-in page that takes the UMS registration
   number and password. Building and running that connection is the University's.
   Until it exists the portal keeps accounts of its own: students create one with a
   registration number and a password chosen for the portal, every other desk is made
   by the Internal Team and opened with a one-time setup code, and a password is stored
   only as a salted scrypt hash - never logged, never sent anywhere
   (`src/workflow/accounts.py`).
6. **Every terminal action requires explicit human confirmation.**
7. **Prediction output is remediation guidance, never discouragement.** "Adding X raises the
   likelihood", never "do not apply". The system must not become a self-fulfilling filter.
   *Changed 26 September 2026 by the supervising faculty:* Heads of Department were receiving
   nominations from students who miss a published bar - a CGPA of 3.5 on a category that
   needs 5.0. A nomination that misses a **published eligibility bar** can no longer be saved
   or sent, and the student is told which bar, their own figure and what the bar needs
   (`src/eligibility/gate.py`). Only bars the Manual publishes stop anything, and only where
   it leaves no discretion; where it does - an internship of outstanding quality below 6.0,
   attendance measured at the end of the term, an organisation the University approved
   instead of 80G - the student is warned and nothing is stopped. A figure the student's
   profile leaves blank stops the nomination too when a bar reads it, so a blank CGPA is not a
   way past the bar. Prediction output (Stage D) is unchanged: remediation, never
   discouragement. Rule 1 is unchanged: a nomination that clears every bar still goes to a
   person, and one that is stopped was never in anyone's queue.
8. **Flags attach to documents, not to people.** No warning is associated with a named student
   in any output or log meant for human eyes.

Rules 1, 2, 7 and 8 are enforced by tests that read every string a module can emit —
`TestHardRules` in `tests/test_eligibility.py`, `test_review.py`, `test_extraction.py`,
`test_agent.py` and `test_api.py`; the eligibility check's own sentences are read by
`TestWording` in `tests/test_gate.py`.

---

## 3. Architecture — five stages

| Stage | Function | Method | ML? |
|---|---|---|---|
| A | Document understanding | cascade: patterns → OCR → VLM | Partial |
| A1 | Document typing | learned classifier, phrase table as fallback and baseline | Yes |
| A2 | Evidence integrity | *descoped to future work — see §8* | — |
| B | Eligibility determination | rule engine | **No, deliberately** |
| C | Course mapping | bi-encoder retrieval + cross-encoder reranking | Yes |
| D | Approval prediction | supervised classification + calibration | Yes |
| E | Agentic orchestration | tool-using agent with explicit state | Yes |

Allocation under per-term caps is **integer linear programming**, not ML.

### Stage A — document understanding

Extract into a **fixed schema**: organization, organization_tier, role, start_date, end_date,
duration_months, stipend_amount, issuing_authority, document_type, verification_id.

- Cross-check extracted values against the student's stated claim. On mismatch, **flag** —
  never silently correct.
- Report extraction accuracy **separately for typed and scanned** documents. Performance
  differs sharply and the report must be honest about it.
- Low-confidence extractions surface for human review rather than being accepted.

### Stage A1 — document typing

A nomination arrives as one merged PDF, so every page has to be identified before its
fields can be read or matched to a checklist entry. A 13-way classifier over page text,
with the original phrase table kept in two roles: the fallback when no model is loaded,
and the **baseline every reported figure is measured against** (§13).

- **Grouped evaluation is mandatory.** Pages are generated from templates until real
  packets arrive, and a random split scores memorisation rather than generalisation — a
  gap of 1.000 against 0.639 on the same model. Whole templates are held out, and both
  splits are reported so the difference is visible.
- **The model abstains.** Below its confidence floor the answer is `unrecognised`. A wrong
  type silently removes a checklist requirement a student never sees; an abstention leaves
  it standing and costs one glance. Same asymmetry argument as §8.
- **Measured under OCR damage**, not only on clean text, because the pages it types in
  production came through OCR.
- Reports what a page *appears to be*. Never evidence about authenticity (§2 rule 2) and
  never attached to a person (§2 rule 8).

### Stage A3 — credential research ("Deep Document Intelligence")

`src/research/`. After a document is read, work out what the credential on it is and what
it is worth, rank the categories it supports, and preselect the best one. Built 23 September
2026 at the author's request.

- **Recognition, strongest first:** the University's MOOC list (`data/processed/mooc_list.json`,
  gitignored, rebuilt from `docs/img/7.png` and `9.png` - an NPTEL roll number carries the
  course code the list links); the researched catalogue (`data/reference/credentials.json`,
  62 families, every fee with the page it was read from and the date); a lookup on this
  machine for anything else, kept once learned (`credential_research` table).
- **The lookup runs on the local GPU.** A keyless web search and ordinary page requests
  fetch the issuer's pages; the local model (`src/hardware.py` picks it by VRAM) reads the
  price-bearing extracts. **A price is kept only when the page it cites prints it.** The
  search carries the credential's name and issuer, never the student. Off unless
  `CREDENTIAL_RESEARCH` is set, like every other outbound route.
- **Ranking, never refusal (rule 7).** The fee tiers - Rs 2,000 and Rs 10,000 - are reported
  practice (`data_gaps.md` §5a), not published criteria, so they live in `src/research/schema.py`
  and never in `src/eligibility/constants.py`. They move Grade Upgradation up a ranking; no
  category leaves it. Every practice line is shown labelled "reported practice, not in the
  Manual - the school decides".
- **A payment receipt sets a fee nothing else knows.** Built 24 September 2026. A page that
  calls itself a receipt ("payment receipt", "fee receipt", "order receipt", "tax invoice")
  and that no keyword marker types as anything else becomes `payment_receipt`. This check runs
  after the keyword table, never inside it: that table is the baseline the model card
  reports, and its generated pages label a fee receipt unrecognised. The amount is read off
  the page on this machine (`src/research/receipt.py`): the total's line, or the one amount
  a page prints; several amounts and no total settle nothing. It becomes a certificate's fee
  only where the catalogue and the lookup know none, and only for the kinds whose fee counts
  (industry certification, platform course, unknown). Such a certificate offers "Upload the
  receipt" on its own card, so the student says which certificate a receipt paid for. A
  receipt that arrives another way is paired without asking only when one certificate waits
  for a fee and the receipt's payee is that certificate's issuer. Otherwise the portal asks,
  with "None of these": a semester fee receipt pays for no certificate. A receipt answers no
  checklist requirement and suggests no category, no issuer is asked about it, the claim
  drafter skips it, and routing reads it as administrative.
  The engine takes only the amount from it; the upload itself is held like any other page.

### Stage B — eligibility determination

Pure rule engine, encoding §9. Output: which categories the student qualifies for, and an
explicit reason for each one they do not.

**No ML here.** The thresholds are published and exact; a model would introduce error where
none exists.

**Stopping a nomination that misses a published bar (26 September 2026).** Asked for by the
supervising faculty (§2, rule 7 as changed). `src/eligibility/gate.py` reads the engine's
result for the claimed category and returns *reasons*, which stop the nomination, and
*cautions*, which do not.

- **Stops:** the CGPA floors (Grade Upgradation and RPL 5.0, Projects 6.0, complete NPTEL
  equivalence 7.0, the 10% Attendance Benefit 7.5), Duty Leave's 60% attendance, 65%
  attendance for duty leave asked with a Project or Internship, the year of study (Attendance
  Benefit; Duty Leave for a competitive exam), an indiscipline record (Attendance Benefit,
  Duty Leave), the RPL cap and window, Grade Upgradation after the final mark sheet, family
  business revenue, Community Service under 80 hours, and Grade Upgradation for a qualified
  recruitment exam, a full-term paid internship or an industry grade assessment - which the
  Manual (p.25) sends to UMS, Placement Services, Special Academic Benefit (the author's
  decision, 26 September 2026).
- **Warns only, because the Manual leaves room:** Internship CGPA below 6.0 (committee's
  discretion for outstanding quality), the Attendance Benefit's 65% (measured by the end of
  the term), Revenue attendance below 60% (only the attendance relaxations go), revenue under
  the lowest slab (slabs are read on verified revenue, proven after an ongoing venture
  registers - Figure 3), not sitting the end-term exam (an obligation after registering, not
  an eligibility item), Grade Upgradation through revenue below CGPA 5.0 (criteria.md §12
  item 9), RPL below CGPA 5.0 for a first-year student claiming a CPE course (the Manual's
  second route asks no CGPA), hackathon participation for Grade Upgradation (only positions
  are tabled), no 80G ("or otherwise university-approved"), geo-tagged photographs (a
  document, not a bar), more than three days of Duty Leave for an exam (a cap on what is
  granted).
- **Re-read against the Manual, page by page, the same day.** The first cut stopped revenue
  under Rs 5,000 and "not sitting the end-term exam"; neither is in the Manual's eligibility
  for Revenue Generation, and both are now cautions.
- **Blank figures:** a blank standing figure a bar reads (CGPA, attendance, year,
  indiscipline) stops the nomination; a claim figure no document gave does not - it stays
  "more information needed" for the reviewer, as before.
- **Where it is enforced:** the category tiles (`POST /api/categories/open`, standing only,
  student session, prepare rate bucket, nothing stored), the claim form (Save is off and the
  reason is beside it), and the send itself - `POST /api/nominations/{id}/actions` refuses a
  student's `submit` with 409 on the server's own reading of the sealed draft. An empty
  payload is judged on the standing it carries, which is none.
- **Limit, stated plainly:** until the University's record is read (a UMS read, or the grade
  card uploaded and read), the standing is what the student typed. A student who types a
  false CGPA passes the check; the Committee's record check still compares it with UMS.

Three encodings were corrected on the way, because the check made them matter: Duty Leave's
first-year bar applied to every duty leave (the Manual puts it on the competitive-exam row
only), Duty Leave did not read the indiscipline bar at all, and the "lowest" revenue slab was
the first printed row (Rs 1,25,001) rather than the smallest (Rs 5,000). The three-year
programme rule for the Attendance Benefit (final year only) is now read too.

### Checked on the issuer's site, or explained (6 October 2026)

**His direction, 6 October 2026:** documents prove themselves in different ways - some carry a
badge, some an ID the issuer's site looks up without a login, some a QR code - and the box for
a badge or share link sat inside "All details and how it was checked", which students did not
open. So:

- **A Verify button on each document's own card**, wherever the issuer's site could check the
  document and no page was opened for it. **The system does the checking:** pressing Verify
  runs every automatic layer again on the server's copy - the QR code read off the document,
  the ID looked up with the issuer, the issuer's page opened and read, the signed record, the
  Internal Team's approved recipes - so a site that was down at upload, or a recipe approved
  since, is tried now. A student is never asked to scan a code or search a site (his
  correction, the same day). Only what that still cannot check asks for the one thing no system
  can fetch - a badge or share link the issuer sent to the student alone (Credly, Oracle,
  Microsoft Learn, Accredible) - opened only on the issuer's own domains
  (`src/verification/verify.py`).
- **"Could check" is the server's call**, made when the page was read and sealed with the
  reading: `accepts_link` - the browser route is on, the document is one a badge or link can be
  given for (never an admit card, score card, bank statement, ITR, offer letter, NGO letter or
  other administrative page), and no issuer page was opened for it. **"Checked" means the
  issuer's page was opened and kept**; the system's name match on that page is what the
  reviewer reads next. A document is never called a certificate because it was uploaded
  (his wording rule: "achievements and documents").
- **The send asks.** A student's `submit` is refused with 409 `needs: "verification"` while such
  a document is neither checked nor given a reason (`src/verification/not_checked.py`, after
  completeness and before the reuse declaration). The box it opens lists each document with
  Verify and a reason picker, and sends again.
- **A reason is always enough** (rule 7): picked from a short list (the issuer gave no badge
  or share link, the badge page needs a login, the issuer's site is down, something else -
  which needs a few words). It is the student's statement, stored with the draft by document
  id (rule 8), never phrased as a finding (rule 2), and shown to the reviewer in "Not checked
  on the issuer's site" with the issuer link beside it.
- **A page a saved draft already holds** is verified the same way: `POST
  /api/nominations/{id}/evidence/{document_id}/check` reads the held bytes again through every
  layer, with the badge link when one is given, keeps the issuer page it opened with the
  nomination and replaces the draft's reading. Owner only, draft or open hold only, the upload
  rate bucket.
- **Limit:** the gate exists only where the browser route is on. With it off, nothing can be
  opened, so nothing is asked.

### Stage C — course mapping

Bi-encoder retrieval, then cross-encoder reranking. Fine-tuned with a contrastive objective
and **hard negatives mined from first-round retrieval errors** — semantically adjacent but
incorrect courses, which is the failure mode that matters.

**Mandatory baselines, all three reported:** random ranking, TF-IDF cosine similarity,
zero-shot embeddings without fine-tuning. If the fine-tuned pipeline does not beat TF-IDF
meaningfully, report that as a negative result and recommend the simpler method.

**Who decides, and what the reviewers see (his word, 6 October 2026).** The Standing
Committee decides which course a benefit lands on and how much of it: the whole course,
every CA, or only some of the CAs (one or two of three). The ranked "Suggested courses"
panel was taken off the reviewers' page the same day - the people deciding know the courses,
and a list of guesses beside their decision was of no use to them (the student's page had
already dropped it on 26 September). Stage C still runs and is still measured for the report;
nothing on a reviewer's screen shows its ranking.

What the Committee decides is recorded instead: on "Recommend" - the Committee's pass to the
Category Incharge, named since 10 November 2026 as the Committee's own screen in UMS names
it - the member picks how much (whole course / every CA / some CAs, with which ones / not a
course or CA benefit) and types the course (`src/workflow/grant.py`, `POST /api/nominations/{id}/actions`
with `grant`, refused on every other move). It is kept on the nomination, said in the same
move's history line, shown to the Incharge under the claim, cleared when the student sends the
nomination again, and carried into the decision sheet's "Course" and "Exempted" columns for an
accepted nomination. Recording a person's grant is not the system granting anything
(§2 rule 1).

### Stage D — approval prediction

**Accuracy is explicitly rejected** as a metric (class imbalance). Use precision, recall,
PR-AUC, calibration curve, Brier score.

**Validation is forward-chaining, never a random split.** Outcomes are time-ordered; a random
split leaks future information into training.

### Routing to a Head of Department (23 September 2026)

**Changed on 5 October 2026 by the supervising faculty:** a student who has a Head of
Department allocated sends every nomination to that Head of Department first, whatever it is
about. That Head of Department decides who reads it: they keep it, or send it on to a Head of
Department chosen from a list the system builds - those who cover what the claim is about (rule 2
below reads it), best fit first, each with their open forms, a full desk not selectable
(`assign.forward_options`, `assign.forward`; `/api/nominations/{id}/forward-options` and
`/forward`). Sending is confirmed, carries the sender's name and note, moves who reads the
nomination and decides nothing; the receiver can send it back to the student's own Head of
Department. Administrative claims stay with the student's own. The rules below still route the
nominations of a student with no Head of Department allocated.

**Also on 5 October 2026 (his word): no limit per Head of Department by default.** Rules 4 and 5
below apply only when `PORTAL_HOD_CAPACITY` is set; unset, nobody is ever full and nothing waits,
and "Send to" lists each Head of Department with how many they hold, not a maximum.

A submitted nomination goes to one Head of Department on the Standing Committee
(`src/routing/`), by the faculty's rules:

1. **Administrative documents** - admit card, score card, application form, bank statement - and
   the categories resting on them (attendance benefit, duty leave, community service, semester
   abroad) go **only** to the student's own Head of Department, allocated by the Internal Team.
2. **Anything else goes by subject domain.** The title, what was read off each page, the pages'
   own text and the note are read for one of 14 fixed domains - by keyword (quoted in the
   routing reason) and, with the course-mapping encoder loaded, by meaning, so a patent that
   names no keyword of its field still lands with someone who covers it.
3. **The student's own Head of Department takes it whenever they cover the domain**, however many
   forms they hold.
4. **Otherwise the best fit with room**: one who teaches a course the claim maps to or wrote a
   benefit sentence it fits, then the fewest open forms. At most `PORTAL_HOD_CAPACITY` (10) open
   forms each.
5. **Everyone in the domain full**: it waits, seen by nobody on the Committee, and moves to the
   first Head of Department who has room - on every Committee decision, profile or account change.
6. **Nobody covers the domain**: the student's own Head of Department; with no allocation, the
   whole Committee (the pool) - which is also everything when no profiles exist, so the
   single-desk Committee still works with none set up.
7. **Returned and resubmitted: back to the Head of Department who returned it**, full or not - no
   shopping for a different reviewer.
8. **The documents choose the domain.** The student's title, note and typed claim are read only
   when the pages name no field, so nobody picks their reviewer by choosing their words.
9. **At most 10 nominations with reviewers per student** (`store.MAX_UNDER_REVIEW`), and a freed
   slot goes to the waiting student with the fewest forms already on a desk.

A Head of Department keeps a **routing profile** (their own tab, or the Internal Team for them):
domains, courses taught (code and name), and **benefit sentences** in their own words. A sentence
is rewritten to English by the note rewriter and read by rule into courses, achievement kinds,
named credentials, the benefit and the domains; it is their own guidance, labelled so, used to
route and shown beside a matching claim, and never a published criterion.

**What routing is not.** It decides who reads a nomination first, never what happens to it
(rule 1). The reason is written down with every decision; a reviewer reads it in full, a student
reads where the nomination is and never who has it.

### Holding an incomplete nomination (25 September 2026)

Asked for by the supervising faculty: a Head of Department who finds something missing can
put the nomination **on hold** instead of returning it (`Stage.ON_HOLD`,
`src/workflow/models.py`). The hold says what to add and gives a deadline - a date, meaning
the end of that day in India, at most `MAX_HOLD_DAYS` (30) ahead.

- **It stays on the same desk.** The Head of Department keeps seeing it, marked "on hold
  until…"; it does not count against their ten open forms while it is with the student.
- **The student is nudged** wherever they are in the portal: what was asked, the deadline,
  the days left. They add pages or change the draft in place and send it back. Once the
  deadline has passed, the student is told so once, in a box at the first sign-in that finds
  it. The server keeps which deadline it told (`hold_told`), so another link to the portal,
  browser or phone does not show the box again (23 November 2026).
- **Sent back in time, it returns to the same Head of Department**, without being routed
  again, and the history shows the hold and what came after.
- **After the deadline the student can no longer change or send it**, checked by the store in
  the same statement as the write. The Head of Department decides: give more time, return or
  reject. **Nothing moves on its own when the deadline passes** (rule 1) - auto-rejection was
  deliberately not built.
- **Only the Committee holds.** A hold at the Category Incharge would let a page added
  afterwards reach the Incharge without the Committee having seen it; the Incharge keeps
  Return.

### Writing a reviewer's note (25 September 2026)

Every decision carries a note to the student, and a desk working through a hundred forms
types a hundred of them. A reviewer now types a few words ("reject no proof") and presses
**Write it properly**; the local model on this machine writes them out as a clear, polite
message (`src/committee/decision_note.py`). The reviewer reads it, changes anything, and
confirms the decision as before (rule 6). The written version is discarded - the reviewer's
own words come back, tidied, with the reason - if it drops a number or a web address the
reviewer wrote, adds a number they did not write, or calls a document fake or genuine
(rule 2). Quick reasons, and the packet's own missing documents as "add this" items, are one
tap each.

### The reviewers' desk: a list, then one nomination (10 November 2026)

The Standing Committee already works from a list in UMS: one row a student, with the
reference, registration number, name and CGPA, the days waited and a button to open it,
then a box with **Recommend** and **Not recommend**. The author's ask was to make this
portal easier and faster than that screen, not different from it. So a reviewer's page is
two states of one page (`frontend/src/portals/Worklist.tsx`, `ReviewPortal.tsx`):

- **The list**, the whole width. A row carries the reference, the student and registration
  number, the CGPA the student stated (kept beside the payload in `nominations.glance`, so a
  list still reads no payload), what is claimed, and how long it has waited. Three piles with
  their counts - to decide, on hold, done - and all of them together; it opens on what waits
  for this desk, oldest first. A hold past its deadline is this desk's again and says so.
  One search box covers name, number, reference and claim, on this list only. An Incharge's
  row carries what the Committee granted. A phone shows each row as a card.
- **One nomination**, under a bar that stays in place as the page scrolls: the way back,
  previous and next, History, and a button for each move this desk may make. A press opens
  the confirmation already on that move, with the keyboard in the first thing it needs and
  the confirm button always in view. Once it is confirmed, the next nomination that waits
  opens by itself, and the last one returns to the list. Checked on a copy of the portal's
  data: a hold is three presses and a few typed words, a recommendation three presses, and
  neither goes back to the list.

The Committee's moves are named as its own screen names them - Recommend, Not recommend,
Hold, Return. The server's moves and what each does are unchanged (`approve`, `reject`,
`hold`, `return`), each is still confirmed by the person who makes it (rule 6), and under
the chosen move one line says where the nomination goes and what the student is told. A row
says nothing about a document: where a file needs a second look is said on the open
nomination, beside the file (rule 8). The list a reviewer sees is still the server's answer
and the buttons are still drawn from the moves the server allows that account - the page
filters and orders rows, and decides nothing about reach.

### The oversight desks: analytics, reports and the assistant (25 September 2026)

Three desks read the analytics (`src/analytics/`): a **Head of Department** counts their own
department's students - those the Internal Team allocated to a Head of Department of that
department - and the **Head of School** and the new **Coordinator of School** (`Role.COS`,
same reach, read-only, no reviewing) count every department. Faculty Members, Category
Incharges, students and the Internal Team are refused. Reach is settled from the session on
the server; nothing a page sends can widen it.

**What the page counts.** Registered students (school and department), the funnel from
registered to accepted, outcomes by category and department, submissions and decisions over
time, how long each desk takes and what has waited longest, holds past their deadline, why
nominations were not accepted (kinds of reason counted by keyword, examples with names
removed, and a summary written by the local model and checked like the reviewer's note),
what gets accepted in every category (the issuer printed on the documents - a platform, a
company, an NGO, a journal, a patent office), who applied most, each reviewer's workload,
the courses claims were matched to, and every student with their outcomes.

**Names beside outcomes: the Head of School and the Coordinator only** (decided with the
author on 25 September 2026). A Head of Department reviews these students' next nominations,
so their page lists who applied most by count and never a named tally of what was decided -
an outcome filter cannot turn that list into "rejected most", their reports hold no names,
registration numbers or claim titles, and reasons reach them with names taken out. This is
rule 8 applied to the new pages, and the earlier decision that a reviewer is never shown a
student's rejection history.

**Reports.** The master report and each particular one, as a designed Excel workbook (cover,
styled sheets, charts), a plain one, or CSV (a ZIP of CSVs for the master). Built in memory,
never kept on the server, text never written as a live formula, every download in the
security log with who took it.

**The assistant.** A question in English or Hinglish is read into a request from fixed lists
- a topic, categories, outcomes, departments, dates, a format - and the server computes the
answer and builds any file from the asker's own snapshot. The model is never shown a row and
never writes a query. **Which reader reads the question is measured**
(`scripts/benchmark_assistant.py`, 30 staff questions, 25 September 2026): Qwen2.5-3B alone
read 8 exactly, the model with keyword rules filling its gaps 12, the keyword rules 30 - on
the questions their rules were written against, so an optimistic figure that needs questions
from real staff. The rules therefore read first and the model reads only what they cannot
place. On a lab card with a larger model, rerun the benchmark before giving the model more.
A file the assistant offers is held as a request only - built again on download from the
downloader's own reach - so no report sits on disk and any worker process can answer.

### Stage E — agentic orchestration

The agent receives a goal and plans across tools: extract evidence → check eligibility →
retrieve mappings → identify missing documents → assemble draft → **stop and ask for
confirmation**. State is explicit, not a transcript.

Evaluation is **task-level**: completion rate, tool-call correctness, step count on held-out
scenarios. Not output fluency.

**A run may not finish while applicable work is outstanding.** The loop refuses
`stop_and_confirm` while any tool is ready, applicable and unrun, and names what is left.
Without this a planner can reach a draft by skipping a step — a 3B model did exactly that
on 28 August, handing over a nomination assembled without reading the student's uploaded
documents, and scoring 100% completion for it. Legality was enforced; sufficiency was not.
"Applicable" is distinct from "runnable": `read_evidence` can always run, but with no
uploads it is a no-op and must not block a correct handover.

**Completion rate alone is not the measure.** It scored that run a success. The `correct`
metric — every required tool reached, nothing forbidden touched — is what caught it, which
is why both are reported and why neither is dropped for being redundant.

---

## 4. Method selection

Machine learning is used only where the target function is unknown and must be inferred.
Where it is published and exact, use rules or exact optimisation.

| Sub-problem | Method | Why |
|---|---|---|
| Eligibility thresholds | Rule engine | Published and exact |
| Allocation under caps | ILP | Hard constraints, exact optimum computable |
| Evidence extraction | Cascade, model last | Layouts are fixed where known, unknown where scanned |
| Course mapping | Dense retrieval + reranking | Semantic judgement, no lookup table exists |
| Approval prediction | Supervised classification | Decision function unpublished; learn from outcomes |

### Explicitly rejected

- **Reinforcement learning.** Considered for allocation. Rejected: hard constraints with an
  exactly computable ILP optimum mean an approximate policy is strictly worse. No environment,
  no reward signal, insufficient episodes.
- **Collaborative filtering.** No user-item interaction matrix. This is cold-start,
  content-based.
- **Training from scratch.** Dataset scale does not support it. Fine-tune pre-trained encoders.
- **Graph neural networks.** No justification for a graph formulation here.

This scoping is itself part of the contribution.

---

## 5. Security

### Already-satisfied controls

No write access to any institutional system; mandatory human confirmation on every terminal
action; no credential collection; no record modification.

### Prompt injection — the primary attack surface

Stage A feeds untrusted user-uploaded content into a model. A malicious document can embed
hidden instructions in white text, metadata, or invisible layers.

Five defences, all implemented:

1. **Document text is data, never instruction.** Wrapped in explicit delimiters, never
   concatenated into an instruction position.
2. **Schema-constrained output.** The model returns only the fixed field set. Names outside it
   are dropped, not merged.
3. **Sanity bounds on extracted values.** Stipend above a threshold, durations beyond the
   academic calendar, dates in the future → flag.
4. **Instruction-pattern detection**, and every value from a document containing such text is
   held for confirmation — because a pattern will happily read a number out of the injected
   sentence itself.
5. **No extraction result triggers an automatic decision.** Everything reaches a human. This is
   architectural, not a filter, and it is the strongest of the five.

### Upload security

File-type whitelist (PDF, JPG, PNG); **magic-byte validation**, never the extension; size caps
per file, per nomination and per student. A PDF's text is read by a pure-Python parser
(pdfplumber) in a worker thread, from the first 40 pages only; nothing in the file is executed,
and embedded JavaScript, launch actions and external references are never run or fetched -
flagged for the reviewer when they stand in the file's uncompressed structure (one hidden
inside a compressed object stream is not seen). PDFium, the compiled library that draws a
PDF's pages, runs in a process of its own under a memory limit and a clock (below).
**Production requirements, not built:** that process with fewer rights than the server's own -
it is a separate process, not a sandbox - and a malware scan before processing.

### What a file may cost to read (13 November 2026)

The size cap bounds what is sent, not what it becomes. A PDF keeps its bytes compressed: ten
megabytes of zeros are ten gigabytes once unpacked, and sixteen kilobytes of file can spell
sixteen million characters. Neither reader stopped either. pdfminer, under pdfplumber,
inflated with no ceiling and turned each character into an object of about 2 KB, at 25
microseconds each. PDFium, which draws a page for OCR, QR codes and links, keeps every chunk of
a stream it inflates until the stream ends, and when it runs out of memory the process - the
server - ends with no traceback. Read in pdfminer.six 20260107, and in PDFium at chromium/7999,
the revision pypdfium2 5.13 ships.

So a PDF is **measured before anything opens it** (`src/extraction/unpacking.py`). Every stream
is unpacked once under a ceiling, and found two ways: the raw bytes are swept for Flate wherever
a stream begins, and the file's own listing is followed through chains of filters, filters named
by reference, and encryption. A file past a limit is refused at the door in one sentence that
says what to send instead. It is a refusal of the file's format, as the megapixel limit on a
photograph is: nothing is said about the document or its sender (§2 rules 2 and 8), and the log
line carries the file's hash and no name.

| Limit | Value | Largest in the 11 PDFs on the development machine |
|---|---|---|
| One stream, unpacked | 64 MB | 24.9 MB - a certificate's whole page as one picture, in a 0.21 MB file |
| Everything that is not a picture, together | 16 MB | 1.38 MB |
| The whole file | 256 MB | 25.1 MB |
| Objects pdfminer builds from one page | 150,000 | 5,292 |
| Objects in one reading of up to 40 pages | 600,000 | 43,261 |
| Bytes parsed in one reading, a form counted each time it is drawn | 32 MB | 1.06 MB |

The second row matters most. It is what a reader turns into objects, and PDFium measured 52 MB
of memory for each megabyte of small text operators, so 16 MB is about 0.8 GB at the very worst.
A stream that calls itself a picture but is what a page names as its contents is counted in that
row, not as a picture.

pdfminer's own unpacking is replaced by one with these ceilings at every step, and the objects
it builds and the bytes it parses are counted as it goes; a page past a count has no text layer
and goes on to OCR like a scan. On the 246 streams of those files the replacement gives the same
bytes as pdfminer's own, and reading all eleven took 7.59 s with the limits against 7.87 s
without. Measuring a file costs 5 to 140 ms and is remembered by its hash. A test pins the
pdfminer source the replacement was written against, so an upgrade fails there first.

Reaching a count is itself the cost. The 2 KB file of forms that draw forms (below) takes
pdfminer 9.5 s to reach the count of a page's objects, and one upload is read three times over
- for its fields, for the address printed on it, for the pictures on its first page. Through
the real server it held an upload slot for 28 s, and for 28 s more each time it was sent
again. The same bytes are stopped at the same place every time, so a reading that was stopped
is remembered by the file's hash (256 of them, while the server runs) and the next reading of
those bytes is not begun: 6.9 s for the first upload now, 0.03 s for the same file again.

**What measuring cannot bound** is the work a page asks for once it is being drawn. A file of
2 KB - five forms, each drawing the next ten times, a hundred thousand drawings in all - holds
no stream larger than a few hundred bytes, and took PDFium to 588 MB in 0.45 s without
finishing; ten times the forms is ten times the memory. Nothing can interrupt a library call
from inside the process that made it.

### PDFium in a process of its own (13 November 2026)

So the server does not call PDFium. It starts a small program (`src/extraction/pdfium_helper.py`)
that does, hands it one file at a time over a pipe, and waits for the answer
(`src/extraction/pdfium_guard.py`, whose three functions are the only way to PDFium from
anywhere in the project).

| Rule | How |
|---|---|
| A clock | 20 s for one answer (`PDFIUM_HELPER_SECONDS`, an hour at most). Past it the helper is ended and started again for the next file. |
| A memory limit it cannot lift | 1024 MB (`PDFIUM_HELPER_MEMORY_MB`), set from outside: on Windows a job object (`process_limits.py`), which also allows the job one process, shows no dialog when the process fails, and ends the helper when the server ends, however it ends. Elsewhere the helper lowers its own address-space limit and watches for its parent. |
| A file that stops it is not given to it again | Remembered by hash (256 of them, while the server runs), so a held page that is read at every opening costs its 20 s once. A helper that merely ended is asked once more, fresh, before the file is held to be the cause - a process can be ended by something else. |
| One file in, one answer out | Nothing pairs an answer with its file but their order. So from the first byte of a file sent until its answer is taken, anything that cuts the wait short ends the helper with it. Without that rule a wait that failed left the answer on its way, and the next file - another student's - was given it: shown with two blank test pages, where a page asked for at half scale came back as the page before it. |
| Nothing it sends back is trusted | An answer is a JSON header and raw bytes, never a pickled object. Every length is checked before that much is read, every picture against the size it claims, every address filtered again, and an answer that does not check out ends the helper. Its own words about a failure are cut to one printable line of 300 characters before they reach the server's log. |
| It knows nothing it does not need | Started in Python's isolated mode on its own file, which imports nothing of this project, with sixteen environment settings passed by name - not the server's key, not the mailbox password. |
| It is started with the server | So the first upload does not wait for it, and one that cannot start is an error in the log at startup, with what it costs and the switch that does without it. A start that failed is not tried again for 60 s; until then a PDF is one with nothing to draw, at once, where four readers a file would each have waited a minute. |
| A reading made without it is not kept | A reading is kept by the file's hash and handed back ever after. One made while PDFium gave no answer about the file - no helper, one stopped at the clock on a machine that was only busy, or the server itself short of memory for the pictures the helper sent - is given back and not kept, so the next reading of the file tries again. A file PDFium itself says it cannot open is an answer about the file, and is kept. |

Every reader already treated a PDF that could not be drawn as one with nothing to draw - no
tier lowered, nothing said about the document - so a stopped helper needed no new path (§2
rule 2). A file whose streams could not be measured (a password, an LZW stream, damage the text
reader cannot get past) is drawn in the helper like any other, because there it can be stopped;
with the helper switched off (`PDFIUM_HELPER=0`, PDFium inside the server as before) it is not
drawn at all.

Measured on the development laptop: the helper starts in 0.39 s and adds 27 ms a document - the
eleven real PDFs drawn for QR codes, OCR, links and the layout profile, 597 MB of pictures, took
4.41 s through the helper against 4.12 s inside the server, with identical pixels. The most
memory those files asked of it was 182 MB.

Run through the real server on a copy of the database, with the helper's limit lowered to
400 MB for the run: the 2 KB file was answered in 6.9 s as a file that could not be read on
this machine, for a person to read. The helper was stopped at its limit and a new one read the
next scan; the server's own memory rose by 118 MB and came to no harm; and its health check
went on answering while the file was read, the slowest in 0.4 s. Ended from outside, with no
shutdown of its own, the server took its helper with it every time, in under 2 s. With a helper
that could not start, the server said so once as it started, answered a scan in 0.18 s without
keeping that reading, and read the same scan by OCR once the helper was back.

**What is left.** One helper serves the whole server, as one lock did before it, so a file
that holds it for its 20 s holds up everybody else's OCR and QR reading for that long; several
helpers with turns taken for them, as the browsers have (§6), is the next step. A file made to
be slow for the text reader still costs its first reading - those 6.9 s of one upload slot -
and uploads do not yet take turns by person. And a process of its own is not a sandbox: the
helper runs as the same user as the server, so this contains a crash, a hang and a memory grab
- not code that has taken PDFium over.

### Data protection

TLS in transit, encryption at rest. Institutional data anonymised: pseudonymous IDs, CGPA and
attendance as **bands**, never exact values.

**Retention - what goes and what stays after a decision.** Source pages are held while a
nomination is under review and deleted the moment no review is outstanding
(`Store.purge_evidence`), with the issuer-page pictures taken for them. What stays with the
nomination's record is everything read off those pages: the extracted fields, the **form
details** (date of birth, gender, category, parent's name and mobile, address, payment
reference) and the **photo and signature crops**. Keeping these was decided on 2026-09-22.
Pinned by `tests/test_retention.py`, so changing it is a decision rather than an accident.

While a page is held, the reviewer's reading of it is kept in the page's own row
(`evidence.reading`, since 2026-10-28), so a page is read once instead of on the first open
after every server start - which had cost a reviewer 1-5 s per PDF and 25 s per scan. It is
made on the server from the page's bytes, never taken from a browser, is read again when the
reading rules change, and is deleted with the row. Pinned by `tests/test_read_endpoints.py`.

One caveat belongs beside it: permission from the University is not the same thing as
compliance with India's Digital Personal Data Protection Act, 2023. A production deployment
needs a stated retention period and a lawful purpose for these fields.

**Nothing reaches an outside AI service.** Every model runs on this machine: the note
rewriter, claim drafts, credential research, syllabus expansion and the Stage E planner all
use the local instruct model, and Stage A reads documents by layout, text layer and local
OCR. A scan OCR cannot read is flagged for a person rather than sent anywhere. No API key is
read, so there is no hosted route to mask identifiers for.

### Access control and audit

Role separation — a student sees only their own data; the committee role is distinct.
Authorization enforced at the API layer, not only in the UI. Session timeout. Immutable audit
log: who, when, what.

### Hardening against an attacker (23 September 2026)

The system was asked to withstand a red team of students with accounts, the same network and
browser tools. The full threat model, every control with the attack it answers, how to run a
session and what is not claimed are in [`security.md`](security.md). In short:

- **Sign-in.** A tab per desk and a password per account (rule 5 as changed); staff accounts only
  from the Internal Team, opened with a one-time setup code; students self-register with an
  8-digit registration number only (staff numbers are shorter). Demo accounts off unless switched on; attempts counted before they are compared; locks on
  (login ID, device) so no stranger can lock a desk out; unknown IDs treated exactly like real ones;
  typed IDs kept only as keyed hashes; passwords as salted scrypt with the cost stored.
- **Sessions.** Tokens stored as hashes, 60 minutes idle and 12 hours at most; one live session
  per account, the older window told it was signed in elsewhere.
- **What reviewers read.** Everything the server prepares for the browser to carry back is sealed
  (HMAC, per student and category); a draft whose sealed parts were changed is refused and logged.
  Pages attach to drafts only; a decision is compare-and-set.
- **Every request.** Host check, body limits, per-device rate limits, security headers and a strict
  CSP, no API map; uploads parsed off the event loop behind a fixed number of slots; issuer
  redirects checked hop by hop; background discovery and research on a budget.
- **Detection.** Every refusal is in the Internal Team's security log — an address and at most a
  handle, never a code — and never on a reviewer's screen (rule 8).

### Implement now vs document only

**Implemented:** file validation, prompt-injection defences, schema constraints, audit log,
basic RBAC, the hardening above, and local-only models, so no document or note leaves the
machine to be read.
**Documented as production requirements:** encryption at rest, malware scanning, retention
automation, full RBAC matrix, and the PDFium helper run with fewer rights than the server.

---

## 6. Cost

Nothing consumes API tokens. Every stage runs on local hardware: embeddings and the instruct
model on the GPU, Stage D in scikit-learn, and no API key is read anywhere (decided 24
September 2026, when the last hosted routes were removed).

**The system runs entirely on local hardware.** That is a deployment property as much as a
cost one: an institution adopting this inherits no per-nomination bill and no vendor
dependency, and a student's certificate never leaves the machine it was uploaded to.

### The extraction cascade

    cache → known layout → PDF text layer → local OCR

All four are free and local. A document local OCR genuinely cannot read is flagged for a
person to read. The route taken is recorded on every extraction, so the share each route
carries is **measured, not asserted**.

Level three — the known-certification registry — gives the system a property worth reporting:
**cost per document falls as usage grows.** Once a provider's layout is described, every
certificate of that kind is free forever.

### Agent budget

Hard cap on steps (8), then stop and report. Only relevant state is sent per step, never full
context. **The agent is not used for deterministic steps** — a deterministic planner handles
the common case and is the baseline any model planner must beat.

### Development discipline

Cache every model call to disk from the first line of code: the same document is reprocessed
dozens of times while a pattern is tuned, and that is where the cost would be. Develop against
five documents, not fifty. Keep prompts short.

### Report a cost table

| Config | Accuracy | Tokens/doc | Cost |
|---|---|---|---|

With a stated tradeoff conclusion. Reporting the cost-accuracy tradeoff answers the "can this
actually be deployed" question that an accuracy figure alone does not.

### Capacity - how many people at once (measured 25 September 2026)

`scripts/load_test.py` against an isolated copy on the development laptop (16 logical CPUs,
the load generators on the same machine), with the students' queue read that every open
page repeats:

| Server | Students' queue reads a second | Median wait |
|---|---|---|
| one process | about 430 (100 at once) | 240 ms |
| four processes (`--workers 4`) | about 1,700 (100 at once) | 20-35 ms |
| four processes, mixed load - students, reviewers opening files, the analytics | about 855 (200 at once, no pause between requests) | 110-270 ms |

A page in use asks every 4 seconds and an idle one every 30 (`frontend/src/usePoll.ts`), so
four processes on this laptop carry several thousand open pages. What does not multiply:

- **The GPU answers one model request at a time.** An interactive request (the assistant, a
  reviewer's note, a summary) waits at most `INTERACTIVE_WAIT_SECONDS` (15) and is then
  answered without the model - the reviewer's own words, the counts' summary - rather than
  queueing for minutes. Only questions the keyword rules cannot place go to the model at all.
- **Each worker process loads its own models.** Run the model-backed routes on one process and
  the rest on several (by path, at the reverse proxy), or several processes with
  `POLISH_LOCAL=0` beside one with the model.
- **The rate limiter and the reader cache are per process.** With four workers a device's
  limit is four times the figure; a shared store (the database) is the fix if that matters.
- **SQLite takes one write at a time.** Writes here are milliseconds each (a submission, a
  decision); a University-wide deployment should still move to PostgreSQL.
- **Uploads are the heavy request**: PDF parsing and OCR, four at a time per process.

### Capacity - a crowd uploading at once (measured 25 October 2026)

A copy of the database on the same laptop (RTX 3050, 4 GB), `scripts/serve.py`, and N
students starting together, each signing up, reading one certificate, preparing, saving,
attaching it and sending - with ten reviewers' queues open beside them and a health check
every half second. Before the fixes of that day:

| Crowd | Before | After |
|---|---|---|
| 100, no model | the server crashed at 28 s (PDFium, `pdfium_guard.py`) | all 100 sent in 27 s; reviewer queue median 0.1 s |
| 500, no model | at 256 connections all refused in 0.7 s; at 1024, 481 sent in 163 s, health check up to 24 s, reviewer queue p95 34 s | 402 sent in 110 s, 91 told the server is busy; health check p95 2.3 s, reviewer queue p95 3.9 s |
| 40, model on | 26 sent; health check up to 8 s, reviewer opening a nomination p95 22 s | 21 sent; health check under 1 s, reviewer p95 0.5 s |
| 100, model on | none sent in 7 minutes; every page frozen (health check 35-86 s) | 20 sent in 100 s, 80 told the server is busy; health check p95 0.01 s, reviewer p95 0.3 s |

What is left is the card itself. One model answer takes about 10 s here and a student's
nomination asks for about three, so with every model feature on this laptop serves roughly
two students a minute at full quality; past that, an upload waits at most a minute for a
reading slot and is then asked to try again, and the note and title fall back to the
student's words and the plain template. Everything else stays answering. More GPU, or a
model server that batches requests, is what raises it - not more web processes.

### Capacity - browsers for the issuers' pages (measured 10 November 2026)

Every browser route starts a Chromium of its own, so a page opened for one student's
certificate shares no process, cookie or cache with a page opened for another's. Nothing
counted them: the four upload slots cover reading a file, and the browser stage runs after
that slot is given back, so a class uploading certificates together started one browser for
each student at the same moment. `scripts/measure_browser_slots.py` starts N checks together
against a page served from the same machine (no request leaves it), on the development
laptop with 16 logical processors and 4.7-4.9 GB free:

| Checks arriving together | Browsers at once | All answered in | One check, once it has a browser | Memory only the browsers hold | Processors |
|---|---|---|---|---|---|
| 8 | 8 - not counted, as it was | 5.1 s | 4.6 s | 3.1 GB | 84%; a second run lost one browser |
| 8 | 4 | 6.3 s | 2.6 s | 1.9 GB | 53% |
| 24 | 24 - not counted, as it was | not run: about 8.2 GB needed | - | - | - |
| 24 | 6 | 15.2 s | 3.0 s | 2.3 GB | 87% |
| 24 | 4 | 18.5 s | 2.5 s | 1.7 GB | 65% |
| 24 | 3 | 22.4 s | 2.3 s | 1.3 GB | 54% |

So a browser starts only inside a slot (`src/browser_slots.py`, `VERIFICATION_BROWSER_SLOTS`,
four unless set, for each server process). The rest wait on the event loop holding no worker
thread. One that waits a minute gives up, and a job is cut off after two minutes; every route
already reads a browser that could not be driven as nothing learned - no tier lowered, no
record reported missing - and the Verify button tries again (§2 rule 2). A search form that
could not be reached is no longer remembered as that issuer's answer.

**People take turns for the browsers.** Uploads are limited to thirty a minute for each
network address, which is more than four browsers can serve, so in a first-come line one
account sending files in a loop would keep every browser and everybody behind it would give
up. Each check is counted as the student's whose file is being read - a handle held in memory
while their checks run or wait, never written - and a free slot goes to the person in line who
was given a browser longest ago, first of all to one who has had none. Somebody alone in the
line still gets every slot, and one person's own files keep their order. The Internal Team
trying a method counts as somebody who has had no turn.

---

## 7. Milestones

| Date | Milestone |
|---|---|
| 31 Aug 2026 | Prototype |
| 25 Sep 2026 | Final working model |
| 30 Sep 2026 | Model testing |
| 10 Oct 2026 | Final deployment |

The prototype must work with **zero external data**: course corpus assembled from the
handbook, eligibility rule engine, TF-IDF and zero-shot retrieval without fine-tuning, a
working interface, and Stage A demonstrated on the author's own certificates. Shape over
performance.

---

## 8. Data status

### Available

The EDU Revolution Guide; public certification and MOOC syllabi (NPTEL, SWAYAM, AWS, Cisco,
Microsoft); the author's own documents.

### Requested, blocking

1. **Criteria sheets for all categories** — the guide references them but does not contain them.
2. **Course catalogue** with syllabus units and learning outcomes.
3. **The existing MOOC-to-course mapping table on UMS** — the highest-value item, because it is
   ground-truth labels.
4. Criteria for the three portal categories with nothing published.

### Requested for Stage D

Anonymised historical nominations (category, dates, decision, stage, rejection reason, mapped
course, benefit; CGPA and attendance as bands); past approved achievement→course mappings;
30–50 redacted sample document packets including poor-quality scans; prescribed forms.

**Declared contingency:** if Stage D data does not arrive by 5 September 2026, approval
prediction moves to future scope and the project delivers on Stages A, B, C and E. This was
declared in advance, not after the fact.

### Stage A2 — descoped

Evidence integrity is future work. If reinstated, the design constraint is **flag for review,
never verdict**. The base-rate argument: at roughly 3% fraud prevalence with 90% sensitivity
and specificity, about three-quarters of all flags would be false. That is a property of the
low base rate, not of model quality, and a better model does not fix it. A false accusation
lands on a student's disciplinary record; a missed case remains catchable by the manual review
that already exists. The errors are not interchangeable.

---

## 9. Eligibility reference

Consolidated from the guide. Encoded in `src/eligibility/constants.py`.

| Category | Min CGPA | Attendance floor | Other conditions |
|---|---|---|---|
| Revenue Generation | — | 60% (excl. bonus/DL) | Family business income excluded; ETE mandatory; proof due 15 days before last teaching day |
| Recognition of Prior Learning | 5.0 | — | Max 2 applications/term; exemption in 1 course; B+ required in RPL exam; apply before term start or within 2 weeks |
| Grade Upgradation | 5.0 | — | Claim before final mark sheet issued |
| Projects | 6.0 | 65% for duty leave | Max 2 courses equivalence; up to 3 courses CA equivalence |
| Internship Beyond Curriculum | 6.0 | 65% for duty leave | Exception possible for outstanding quality; stipend > ₹1L may allow full course waiver |
| NPTEL / MOOC (full equivalence) | 7.0 | — | No CGPA bar for partial equivalence |
| Semester Abroad | 6.5 | — | No backlogs (up to 2 exceptional); not first or final semester; passport valid 6 months beyond stay |
| 10% Attendance Benefit | 7.5 | 65% (excl. bonus) | Pre-final/final year only; no indiscipline record; **"up to" 10%, not automatic**; student cannot choose the course |
| Duty Leave | — | 60% (excl. bonus/DL) | Not for first-year students; max 3 days for competitive exams |
| Community Service | — | — | Min 80 hours; 80G-registered organisation; geo-tagged evidence |

### Revenue Generation slabs

₹5,000–10,000 → 1 CA equivalence, 1 course · ₹10,000–24,999 → 1 CA equivalence, 2 courses ·
₹25,000+ → Grade Upgradation · ₹50,000–1,00,000 → 10% attendance relaxation

### Known contradictions in the guide

The engine surfaces these rather than resolving them by assumption:

- **Revenue attendance relaxation** — two tables give different thresholds (the prose benefit
  table vs the Student-Centric Revenue Generation Policy-26271 table).
- **Overlapping slabs** — ₹10,000 falls in two published slabs; any amount from ₹50,000 falls
  in two more. Whether benefits are cumulative or alternative is not stated.
- **Category count** — the portal lists 13 categories; the guide's text says 11 and details 10.
  The three undocumented categories report criteria pending. No criteria are invented.

See `docs/data_gaps.md`.

---

## 10. Category-specific handling

| Category | What is distinctive |
|---|---|
| NPTEL/MOOCs | Cleanest data, public structured syllabi, verification IDs. Built first. |
| RPL | Core mapping use case. Approval still requires B+ in the RPL exam. |
| Internship | Most complex — stipend × duration × org type. Requires organisation tier classification. |
| Revenue Generation | Extract amount from bank statement or ITR to determine slab. Detect family-business income. |
| Projects/Hackathons | Tier I/II/III classification of the host. Position matters; participation alone earns nothing. |
| Grade Upgradation | Scopus quartile for publications, patent status. Optimise against max-credit caps. |
| Community Service | Verify 80G registration. Sum hours to 80. Mapping is trivial — always the CDP course. |
| Duty Leave | Longest document checklist. Highest completeness-checking value. |
| 10% Attendance Benefit | Set expectations: "up to" 10%, and the student cannot choose the course. |
| Semester Abroad | Least AI. Eligibility, passport validity, backlog check, deadline tracking. |

### Verifiability varies sharply

**Public source available:** NPTEL/MOOCs, patents and publications (DOI, patent office),
community service (80G registry).
**No public verification possible:** Internship, Revenue Generation — documents are
self-supplied.

The pattern is worth reporting: **the categories with the largest benefits have the weakest
verifiability.** Manual review effort should concentrate there, because automation cannot help.
For those two, cross-document consistency is the only available signal.

---

## 11. Framing

Pitch as **increasing participation and reducing committee workload**. The framework is well
designed; it is hard to use. This project makes it easier to use without changing policy.

Do **not** frame as a critique of EDU Revolution's design. There is a real equity finding — the
10% Attendance Benefit requires CGPA 7.5, so students who most need time relief cannot get it —
but it is presented later, with data, as a participation-headroom observation. Not as an
accusation.

The system reduces committee workload by changing **where** their time goes: from locating
information to making decisions. It does not replace the committee. Say it that way.

---

## 12. Build order

1. Stage B rule engine — §9 encoded, no dependencies.
2. Course corpus — collect and structure syllabi.
3. Stage C zero-shot — TF-IDF baseline first, then off-the-shelf embeddings. Measure both.
4. Interface — thin, just enough to demo end to end.
5. Stage A on MOOC certificates first, with caching from the first line of code.
6. Stage E orchestration.

Label building runs in parallel from day one. It is the critical path for Stage C.

---

## 13. Engineering standards

- The guide is the source of truth. If a rule is not in it, **flag the gap rather than invent
  one**.
- Never commit institutional data, sample documents, or extracted PII. Gitignore before adding
  any data file.
- Prefer boring, inspectable code. Evaluators will read it.
- **Every model claim needs a baseline comparison.** No metric goes in the report without one.
- Domain modules stay framework-free: the rule engine must be runnable and testable without a
  web server anywhere near it.
- Where a design choice conflicts with §2, the hard rule wins — say so rather than implementing
  the change.
