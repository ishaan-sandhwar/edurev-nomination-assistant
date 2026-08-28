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

**What this does not change.** The comparison is reported as a comparison - these
names agree, these differ - and never as a conclusion about a document or a
person (design rules §2, rules 2 and 8). A name can differ legitimately: a
certificate issued before a legal name change, an initial expanded on one document
and not another, a transliteration. Surfacing the difference helps the reviewer.
Interpreting it does not.

**Still needed:** whether the in-person step applies to every category or only to
Revenue Generation and Internship, and whether the committee records an outcome
from it that a later stage reads.

---

## 6. Stage A2 (evidence integrity) — descoped

Descoped to future work given the timeline. If reinstated, the design constraint is
**flag for review, never verdict**.

The base-rate argument: at roughly 3% fraud prevalence with 90% sensitivity and 90%
specificity, about three-quarters of all flags would be false positives. That is a
property of the low base rate, not of model quality, and a better model does not fix it.
A false accusation lands on a student's disciplinary record; a missed case remains
catchable by the manual review that already exists. The two errors are not interchangeable.
