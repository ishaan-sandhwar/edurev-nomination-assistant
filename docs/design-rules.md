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
   under §3. The Head of School still decides course mapping (the project notes §1).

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
6. **Every terminal action requires explicit human confirmation.**
7. **Prediction output is remediation guidance, never discouragement.** "Adding X raises the
   likelihood", never "do not apply". The system must not become a self-fulfilling filter.
8. **Flags attach to documents, not to people.** No warning is associated with a named student
   in any output or log meant for human eyes.

Rules 1, 2, 7 and 8 are enforced by tests that read every string a module can emit —
`TestHardRules` in `tests/test_eligibility.py`, `test_review.py`, `test_extraction.py`,
`test_agent.py` and `test_api.py`.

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

### Stage C — course mapping

Bi-encoder retrieval, then cross-encoder reranking. Fine-tuned with a contrastive objective
and **hard negatives mined from first-round retrieval errors** — semantically adjacent but
incorrect courses, which is the failure mode that matters.

**Mandatory baselines, all three reported:** random ranking, TF-IDF cosine similarity,
zero-shot embeddings without fine-tuning. If the fine-tuned pipeline does not beat TF-IDF
meaningfully, report that as a negative result and recommend the simpler method.

### Stage D — approval prediction

**Accuracy is explicitly rejected** as a metric (class imbalance). Use precision, recall,
PR-AUC, calibration curve, Brier score.

**Validation is forward-chaining, never a random split.** Outcomes are time-ordered; a random
split leaks future information into training.

### Routing to a Head of Department (23 September 2026)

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
inside a compressed object stream is not seen). **Production requirements, not built:** parsing in a separate sandboxed
process, and a malware scan before processing.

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

One caveat belongs beside it: permission from the University is not the same thing as
compliance with India's Digital Personal Data Protection Act, 2023. A production deployment
needs a stated retention period and a lawful purpose for these fields.

**What reaches a hosted provider, path by path** (masking wired 23 September 2026):

- **The note rewriter's hosted fallback** is sent the note with its identifiers masked.
  `mask_pii` in `src/extraction/security.py` swaps email, phone, PAN, Aadhaar, IFSC, account
  and registration numbers, and each word of the name on the student's account, for numbered
  placeholders; the real values are put back into the answer on this machine. A rewrite that
  loses or changes a placeholder is thrown away and the student's own text stands, the same
  guard as a lost number. It is reached only when the local model is off or could not manage
  the note; the local model reads the note as written, because it never leaves. What is not
  masked: a name that is not on the account (a mentor's, a parent's), because a name is not
  reliably detectable by rule. A Head of Department's benefit sentences go through the same
  rewriter, masked by pattern.
- **Stage A's vision route** sends the file itself, and only for a document with no usable text
  layer that local OCR could not read either. An image cannot be pattern-masked at all.
- **Claim drafts and the Stage E planner** have no hosted route; they run on the local model.

Documents read locally never leave the machine, and with no provider key configured nothing
leaves at all. That is the stronger guarantee, and the one to state.

### Access control and audit

Role separation — a student sees only their own data; the committee role is distinct.
Authorization enforced at the API layer, not only in the UI. Session timeout. Immutable audit
log: who, when, what.

### Hardening against an attacker (23 September 2026)

The system was asked to withstand a red team of students with accounts, the same network and
browser tools. The full threat model, every control with the attack it answers, how to run a
session and what is not claimed are in [`security.md`](security.md). In short:

- **Sign-in.** Demo accounts off unless switched on; attempts counted before they are compared;
  locks on (login ID, device) so no stranger can lock a desk out; unknown IDs treated exactly like
  real ones; typed IDs kept only as keyed hashes.
- **Sessions.** Tokens stored as hashes, 60 minutes idle and 12 hours at most.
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
basic RBAC, the hardening above, and masking of a note's identifiers before a hosted provider.
**Not covered:** a page image sent on the vision route, which cannot be pattern-masked.
**Documented as production requirements:** encryption at rest, malware scanning, retention
automation, full RBAC matrix.

---

## 6. Cost

Only three components can consume API tokens: Stage A's model fallback, Stage E's planner, and
label generation. Stages B, C and D are free — embeddings run locally, Stage D is scikit-learn.

**The system is designed to run entirely on local hardware.** That is a deployment property as
much as a cost one: an institution adopting this should not inherit a per-nomination bill or a
vendor dependency, and a student's certificate should not have to leave the machine it was
uploaded to.

### The extraction cascade

    cache → known layout → PDF text layer → local OCR → vision model

The first four are free and local. Only the last costs anything, and it is reached only by a
document local OCR genuinely cannot read. The route taken is recorded on every extraction, so
the share of documents never reaching a model is **measured, not asserted**.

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
