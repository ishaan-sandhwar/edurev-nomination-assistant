# Data gaps and open questions

What the EDU Revolution Guide does not settle, what has been requested, and what the
system does in the meantime. Nothing on this list is resolved by assumption.

Last reviewed: **26 August 2026**.

> **Partly superseded.** On 26 August 2026 the Division supplied the EDU Revolution
> Manual (37 pp) and the Criteria Cheat Sheet. Both are transcribed in
> [`criteria.md`](criteria.md), which is now the source of truth for published
> criteria. Several gaps below are settled by it — including §1.1, the Revenue
> Generation attendance-relaxation contradiction, which the new documents resolve
> in favour of a 10 / 15 / 20 % ladder.
>
> `criteria.md` §12 lists the contradictions that remain, §13 what changed, and
> §14 what is still outstanding. The largest outstanding items are unchanged: the
> **course catalogue** and the **UMS MOOC-to-course mapping table**, which together
> block Stage C, and the **historical nominations** that block Stage D.

---

## 1. Contradictions inside the guide

### 1.1 Revenue Generation attendance relaxation

Two tables state different attendance-relaxation thresholds: the prose benefit table and
the Student-Centric Revenue Generation Policy-26271 table.

- **Encoded as:** the prose table's slab (₹50,000–1,00,000 → 10% attendance relaxation).
- **System behaviour:** flag `REVENUE_ATTENDANCE_TABLE_CONFLICT` is raised on every
  evaluation where a revenue amount is supplied, naming both tables.
- **Needed:** confirmation of the governing figure from the Standing Committee.

### 1.2 Overlapping revenue slabs

The published slabs overlap at their own boundaries:

| Slab | Benefit |
|---|---|
| ₹5,000 – 10,000 | 1 CA equivalence, 1 course |
| ₹10,000 – 24,999 | 1 CA equivalence, 2 courses |
| ₹25,000+ | Grade Upgradation |
| ₹50,000 – 1,00,000 | 10% attendance relaxation |

₹10,000 falls in two slabs. Any amount from ₹50,000 to ₹1,00,000 falls in two more, and
the guide does not say whether the benefits are cumulative or alternative.

- **System behaviour:** every matching slab is returned, and `REVENUE_SLAB_OVERLAP` is
  flagged whenever more than one matches.
- **Needed:** whether overlapping slabs are cumulative, and the intended treatment of the
  exact boundary values.

### 1.3 Category count

The nomination portal lists **13** categories. The guide's text says **11** and details
**10**.

- **System behaviour:** `CATEGORY_COUNT_CONFLICT` is flagged; the three undocumented
  categories return `CRITERIA_PENDING` with no criteria invented.

---

### 1.4 Grade Upgradation: the portal offers fewer routes than the guide

`criteria.md` §8 tables **nine** routes to a grade upgradation. The portal's own
"Select Achievement Type" list for the category (`docs/img/11.png`) offers **seven**:

> Technical Competitions/Hackathons · Recruitment/Eligibility/Competitive Exam ·
> Patent Filed · Patent Published · Patent Granted · Industry Certifications ·
> Publications

Two differences, and neither is cosmetic.

- **Copyright / Design** is row 3 of the guide's table and is not on the portal at
  all. A student whose achievement is a published design has a benefit in the
  criteria and no way to nominate for it.
- The guide says **"Certifications"**, qualified as *"as recommended by the
  school"* (row 5) or, for a proctored certification, *"≥ B+ in the mapped
  course"* (row 6). The portal says **"Industry Certifications"** — a narrower
  thing. Whether the narrowing is deliberate or a drafting slip is not stated.

- **System behaviour:** the checklist entry is worded to the guide, and the
  category suggester ranks Grade Upgradation *below* Recognition of Prior Learning
  for a plain course completion, with the condition named in the reason rather
  than the route removed. Nothing is refused.
- **Needed:** whether Copyright/Design can be nominated at all, and what the
  school reads "Industry Certification" to mean.

---

## 2. Categories with no published criteria

| Category | Status |
|---|---|
| Social Media Presence | criteria not published |
| Co-curricular / Extra-curricular | criteria not published |
| Earn Extra Credits | criteria not published |

These appear on the portal. A student can nominate under them and the system cannot say
what qualifies. **Needed:** the criteria sheet for each.

---

## 3. Requested and blocking for the prototype (needed by 27 August 2026)

| # | Item | Blocks |
|---|---|---|
| 1 | Criteria Sheets for all categories — Grade Upgradation Criteria Sheet, NPTEL/Proctored MOOC Policy, full Student-Centric Revenue Generation Policy-26271, Semester Abroad Policy | resolving §1 contradictions; §2 categories |
| 2 | Course catalogue with syllabus units and learning outcomes | Stage C — no course corpus without it |
| 3 | **Existing MOOC-to-course mapping table on UMS** | Stage C ground-truth labels. Highest-value item on this list. |
| 4 | Criteria for the three categories in §2 | Stage B completeness |

Item 3 is the single highest-value request: it is ground truth, and without it Stage C
labels must be hand-built at roughly 30–40 pairs per day toward a target of 800+.

**Status as of 25 August 2026:** items 2 and 3 no longer block Stage C *code* - the
corpus loader, label store, retrievers and metrics are built and tested against synthetic
fixtures. They block Stage C *numbers*. `RetrievalReport.is_reportable` returns False
while any input is synthetic, and the rendered report says so, so the distinction is
enforced rather than remembered. The moment a real catalogue lands it is a file drop, and
the same command produces reportable figures.

---

## 4. Requested for Stage D (needed by 5 September 2026)

| # | Item |
|---|---|
| 1 | Anonymised historical nominations — category, dates, decision, stage, rejection reason, mapped course, benefit; CGPA and attendance as bands |
| 2 | Past approved achievement → course mappings (200–300 would materially help) |
| 3 | 30–50 redacted sample document packets, including poor-quality scans |
| 4 | Prescribed forms and templates |

**Declared contingency:** if this data does not arrive by 5 September 2026, approval
prediction moves to future scope and the project delivers on Stages A, B, C and E. This
was declared to faculty in advance rather than after the fact.

---

## 5. Ambiguities the engine currently resolves permissively

Recorded here because they are judgement calls, not published rules. Each resolves the
same way: an absent input never blocks a student.

| Input | Treatment | Rationale |
|---|---|---|
| `is_competitive_exam` not supplied for Duty Leave | the 3-day cap is marked NOT_APPLICABLE | the cap only restricts; assuming it applies would understate eligibility on an unstated field |
| Semester Abroad with 1–2 backlogs | reported MET with a committee-discretion caveat and a `POLICY_CAVEAT` flag | the guide permits up to 2 "exceptionally"; treating it as UNMET would close a case the guide leaves open |
| Any missing numeric or boolean input | criterion is UNKNOWN, category is INDETERMINATE | a missing input is not a failed criterion |

If the committee's practice differs on any of these, the treatment changes — none is a
modelling decision.

---

## 5a. Observed committee practice, not published anywhere

Reported by the author on 26 August 2026 from how the process actually runs. None
of this appears in the Manual or the Cheat Sheet, so it is recorded as practice
rather than encoded as a rule.

| Practice | Consequence for the system |
|---|---|
| For a stipend claim the student is **called in person** | The prepared packet has to be readable in a room with the student present, not only in a browser tab. A printable view is a requirement, not a nicety. |
| The student **shows their transcript** at that meeting | The transcript is the committee's anchor document. The system never reads UMS, so the transcript name is an input the reviewer supplies, not one we extract. |
| The committee then **checks the certificates against it, name by name** | Name agreement across documents is work a human is already doing by hand. It is the highest-value thing the cross-document tier can surface, and it belongs at the top of the reviewer's view. |
| An **ordinary platform course completion** - a free Infosys Springboard course was the example given - is treated as prior learning, not as a grade upgradation | Reported by the author on 29 August 2026. It is consistent with the guide, which conditions the certification rows on a school recommendation or a proctored examination, and with the portal's narrower "Industry Certifications" wording. It is recorded as practice because neither document says it outright, and it is expressed as *ranking*, never as a refusal. |
| The approval chain is **two desks, not three** | Reported by the author on 1 September 2026 from the supervising faculty. Heads of School and of Department sit **on** the Standing Committee rather than after it - consistent with `criteria.md` §1, "Standing Committee — constituted by the Head of School", which had been read as sequence rather than as membership. The desk after the Committee is the Category Incharge. Encoded: `Role.INCHARGE`, `Stage.INCHARGE_REVIEW`, and no head-level stage. The Head of School still decides the course mapping; that is a separate fact and is unchanged. |
| There is **one Category Incharge per nomination category** | Same source, same date. The person holding Revenue Generation is not the person holding Grade Upgradation. Encoded as session state: an Incharge names the category they hold when signing in, and every query and every route scopes to it. |
| A **paid industry certification from Rs 2,000** carries real weight toward a grade upgradation; from **Rs 10,000** it is the strongest case - a grade up in any course, or one grade up in two to three courses | Reported by the author on 23 September 2026. The Manual says only "as recommended by the school" (criteria.md §8 row 5). Encoded in `src/research/` as *ranking weight* and a labelled practice line, never as a benefit the system promises. Exam fees come from issuers' own pages (`data/reference/credentials.json`) or a lookup that keeps a price only when the page prints it. Where neither knows the fee, the amount on the student's own payment receipt is used (design rules §3, Stage A3). No published checklist asks for a receipt, so it answers no requirement. |
| An **ordinary MOOC certificate** is prior learning; a **MOOC on the University's list** for a course being studied is NPTEL/MOOC, earning the whole course's marks or all of its CA marks depending on the MOOC | Same source, same date, extending the Springboard row above. The list is UMS -> MOOC/Certifications -> Registration (`docs/img/7.png`, `8.png`). What decides whole course against CA-only is not stated anywhere; the engine applies the published CGPA 7.0 line for complete equivalence (criteria.md §4) and shows the syllabus-mapping percentage where the list carries one. The author reports the Manual may be revised to match practice. |
| There is **no nomination form** for any benefit | Reported by the author on 14 September 2026 from nominating through the portal, and consistent with the Manual, which names undertaking, application and consent forms but no nomination form. A provisional "completed nomination form" had been listed in nine checklists; it was removed rather than kept as a guess. |

**Built on 5 September 2026.** `holder_name` joins the closed extraction schema and
`src/committee/names.py` compares every name in a packet with every other and with
the name the student stated. Until then the name was **never extracted at all**,
which is why two fixtures carrying a swapped name read at 0.97 confidence and
raised nothing: there was no gap in the comparison, there was no comparison.

**What this does not change.** The comparison is reported as a comparison - these
names agree, these differ - and never as a conclusion about a document or a
person (design rules §2, rules 2 and 8). A name can differ legitimately: a
certificate issued before a legal name change, an initial expanded on one document
and not another, a transliteration. Surfacing the difference helps the reviewer.
Interpreting it does not. Case, spacing, accents, honorifics, surname-first order,
an initial standing for a name and a middle name one issuer omits are all treated
as one name written several ways, and only what survives all of that is reported -
a panel that raises a difference on every spelling variation is one a reviewer
stops reading.

**Still needed:** whether the in-person step applies to every category or only to
Revenue Generation and Internship, and whether the committee records an outcome
from it that a later stage reads.

**Still needed for the decision sheet.** An accepted nomination has to reach the
department that acts on it — Examination updates a grade, Attendance applies a
bonus. Which department that is follows from the **benefit granted**, not from the
nomination category, and no published document maps benefits to departments. The
export therefore fills that column only for Grade Upgradation (Examination) and
the 10% Attendance Benefit (Attendance), where the benefit and the category are
the same thing, and writes "Not published - confirm with the Division" everywhere
else. Requested; no deadline agreed yet.


---

## 6. Stage A2 (evidence integrity) — descoped

Descoped to future work given the timeline. If reinstated, the design constraint is
**flag for review, never verdict**.

The base-rate argument: at roughly 3% fraud prevalence with 90% sensitivity and 90%
specificity, about three-quarters of all flags would be false positives. That is a
property of the low base rate, not of model quality, and a better model does not fix it.
A false accusation lands on a student's disciplinary record; a missed case remains
catchable by the manual review that already exists. The two errors are not interchangeable.

---

## 7. May one achievement be claimed twice? The guide does not say

Raised 2026-09-02, from a first-hand account: the same certificate was submitted to
two nominations and approved both times.

**Nothing in the supplied documents forbids it.** The only reuse limits published
anywhere are per-term application caps, and they exist for exactly one category —
`criteria.md` §7 item 5, *two RPL applications per term, exemption in only one course
per term*. No category states that a given certificate, internship or revenue figure
may back only one benefit, and no category states that it may back several. The guide
is silent, so design rules §13 applies: this is recorded as a gap, not resolved by
assumption.

**Two different things are being confused when this comes up, and they need separating.**

1. *May one achievement map to more than one benefit?* A policy question. It might be
   deliberate — an activity that earns both a Duty Leave and an attendance benefit is
   not obviously wrong. Only the Standing Committee can answer it.
2. *Was the committee told the achievement had been used before?* A record question,
   and the answer today is no. Nothing surfaces a prior use, so a second approval is
   granted without anyone knowing there was a first.

The second is answerable without settling the first, and is worth doing on its own:
a reviewer who is shown the earlier nomination can apply whatever rule they hold.
A system that decides the reuse is disallowed would be inventing the rule §4 forbids
inventing.

**What already exists, and the one thing that does not.** `ExtractedDocument.document_id`
is a SHA-256 content-hash prefix of the file bytes (`src/extraction/cache.py`), and the
`evidence` table is keyed on `(nomination_id, document_id)` — so the same bytes in two
live nominations are already a one-line query. What breaks the check is `purge_evidence`:
evidence rows are deleted the moment a decision is reached (design rules §5), which is
correct retention behaviour and also means the *approved* prior use — the only case that
matters here — has left no row to match against.

Closing it needs a small durable ledger written at submission and never purged, holding
the content hash, any credential identifier lifted by Stage A, and the nomination,
category, outcome and date it was used in. A hash is not the document, so this keeps
the §5 retention property intact, and it names a document rather than a person, which
is what design rules §2 rule 8 requires.

**Built 3 September 2026 — the record half, and only the record half.**

`src/workflow/ledger.py` and a `claim_ledger` table in `src/workflow/store.py`. The
table is the one thing in that database that outlives a decision: a content hash, the
credential identifier Stage A lifted, and the nomination, category, outcome and dates
it was used in. No page, so the §5 retention property is untouched — evidence is still
deleted the moment a nomination settles, and the approved prior claim now survives that
deletion as a row.

- **Written at submission**, never before. A draft is not a submission (design rules §2,
  rule 3), so a document sitting on an unsaved draft is not a claim and is not recorded.
- **Two equalities, no similarity.** The same bytes, or the same credential identifier
  printed on a re-exported file — which is the case that a content hash alone misses.
  Nothing is scored, so the base-rate argument that keeps the integrity flags modest
  (design rules §8) does not apply to this check at all.
- **Surfaced to both sides.** `GET /api/nominations/{id}` carries `prior_claims`, and
  the panel renders for the student as well as the reviewer — before submission, not as
  a return three weeks later.
- **It reports and stops.** No transition is blocked, no wording decides the question
  above, and `tests/test_claim_ledger.py` sweeps every string the feature can put on a
  screen for verdict language. The panel says whose the earlier nomination was — their
  own, or someone else's — and never who (design rules §2, rule 8).

**Observed practice, recorded 3 September 2026.** The Division *has* refused a second
use. A nomination of Ishaan's own was rejected on its second submission with the reason
**"already one time used"**. First-hand, and it is the second first-hand account in this
section pointing in opposite directions - the first was a friend whose repeated
certificate was approved twice.

Both can be true at once, and that is the most useful thing about them. There is one
Category Incharge per category (`design-rules.md` §1) and no published rule either way, so two
desks reaching two answers is exactly what an unwritten rule looks like from outside.

What the system does with it: the student is **stopped at submission** and told what
happened, in those words, with the fact that no criterion states it. They may still
submit by saying why their case is different, and what they write goes into the
append-only history the Committee reads. It is not encoded as a rule, because
`design-rules.md` §13 says an unpublished practice is recorded rather than invented - and
because one rejection and one double approval do not establish which desk was right.

**Still open, and still only the committee's to answer:** whether one achievement may
support more than one benefit, and whether the answer is the Division's or each
Incharge's. Nothing built here assumes an answer.

**Asked of the faculty:** whether one achievement may support more than one benefit,
and whether that answer differs within a category and across categories.

## 8. What the analytics cannot count yet (25 September 2026)

- **Enrolment.** The pages count students **registered on EDU Revolution**, school-wide and per
  department. How many students a school or department has in total is a UMS figure; until
  UMS is connected, participation as a share of enrolment cannot be shown and is not
  estimated.
- **A student's department** is the one their Head of Department is allocated to by the
  Internal Team (`src/routing/profiles.py`). A student nobody has allocated is counted under
  "Not allocated to a department", which is a to-do for the Internal Team, not a department.
- **The mapped course actually granted** is decided by the Head of School and recorded in UMS.
  The analytics show the course the portal *suggested* for each claim, labelled so.
- **Questions from real staff for the assistant's benchmark.** The 30 questions in
  `tests/fixtures/assistant_questions.json` were written by the author, and the keyword rules
  were tuned on them. Twenty questions typed by Heads of Department and the Head of School,
  unseen by the rules, are what would make the reading accuracy a reportable figure.
