# EDU Revolution Nomination Assistant

Agentic AI for academic benefit nomination — EDU Revolution, Division of Academic Affairs,
Lovely Professional University.

Students convert achievements (certifications, internships, projects, revenue, community
service) into academic benefits. Preparing a nomination means reading a 36-page guide,
assembling a document packet, and guessing which course the benefit will map to. This
system prepares the nomination end to end. **The student confirms and submits; every
approval decision stays with the Standing Committee and the Category Incharge.**

## What it does not do

These are architectural constraints, not settings:

- It never approves, rejects, or grants a benefit.
- It never issues a verdict on whether a document is genuine. It flags inconsistencies
  for human review.
- It never submits a nomination, and never writes to UMS or any institutional system.
- It never collects UMS credentials.
- Output for an unmet criterion states the gap and the value that closes it. It never
  tells a student not to apply.

`tests/test_eligibility.py::TestHardRules` asserts these against every string the
engine can emit.

## Stages

| Stage | Function | Method | Status |
|---|---|---|---|
| A | Document understanding | cascade: patterns → OCR → model | **built** |
| A1 | Document typing | trained classifier + phrase-table fallback | **built, trained** |
| A2 | Evidence integrity | — | descoped to future work |
| A3 | Credential research ("Deep Document Intelligence") | UMS MOOC list → researched catalogue → local lookup (web pages read by the local model) | **built** |
| B | Eligibility determination | rule engine, no ML | **built** |
| — | Document checklists | published lists + provenance labelling | **built** |
| C | Course mapping | bi-encoder retrieval, fine-tuned with hard negatives | **built, fine-tuned**; awaiting the catalogue for real numbers |
| — | Cross-encoder rerank | second stage over the top candidates | built, **off by default** — overfits at this data scale |
| D | Approval prediction | supervised classification + calibration | contingent on data |
| E | Agentic orchestration | tool-using agent with explicit state | **built** |

Stage B uses no machine learning by design. The thresholds it checks are published and
exact, so a model would introduce error where none exists.

## It runs on one laptop

Nothing in the prototype requires an API key, a network call, or a paid service. No
document or note is ever sent to an outside AI service: every model runs on this machine.

| What | Where it runs |
|---|---|
| Digital PDFs (NPTEL, Coursera, AWS) | text layer, locally |
| Scans and photographs | OCR, locally on CPU; what OCR cannot read goes to a person |
| Note rewriting | the local instruct model on the GPU |
| Eligibility, checklists, review worklist | pure Python |
| Course mapping | sentence-transformers, local GPU |
| Agent planning | a deterministic planner, or a local instruct model in 4-bit |
| Credential research | the researched catalogue, then web pages read by the local model on the GPU |
| Which local model | chosen from the GPU's memory (`src/hardware.py`): 3B in 4-bit here, up to Qwen3.8-27B on a lab card |

That is a deployment property as much as a cost one. An institution adopting this
inherits no per-nomination bill and no vendor dependency, and a student's certificate
never leaves the machine it was uploaded to. A document local OCR genuinely cannot read
is flagged for a person to read; the pipeline reports how often that happens rather
than assuming it.

## Setup

```bash
py -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

Stage B itself needs only the standard library; `requirements.txt` covers later stages.
`docker compose up --build` skips this section entirely.

```bash
cp .env.example .env            # optional: every setting has a working default
```

`torch` must come from the CUDA index, or pip installs the CPU wheel and the
local agent planner runs without the GPU:

```bash
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cu130
```

`requirements.txt` gives lower bounds, so it installs whatever is newest that day.
To get exactly the versions this was last tested with - every file checked against
the hash its publisher gave - install from the lock instead (Windows, Python 3.13):

```bash
pip install --require-hashes -r requirements.lock --extra-index-url https://download.pytorch.org/whl/cu130
```

On another platform (a Linux GPU machine, say) install from `requirements.txt`, run the
tests, then `python scripts/lock_requirements.py` writes that machine's own lock.

### Environment

Nothing here is required, and there is no API key to set. Every variable below
has a working default.

| Variable | Used by | Required |
|---|---|---|
| `EXTRACTION_CACHE_DIR` | Stage A reading cache | no |
| `AGENT_MODEL` | Stage E local planner (default `Qwen/Qwen2.5-3B-Instruct`) | no |
| `CREDENTIAL_RESEARCH` | Stage A3 lookup for a credential the catalogue does not know or knows without a fee; web pages read by the **local** model; off unless `1` | no |
| `LOCAL_MODEL_TIER` / `LOCAL_MODEL_4BIT` | force the hardware tier (`cpu`, `small-gpu`, `mid-gpu`, `large-gpu`, `lab-gpu`) or the quantisation; `POLISH_MODEL` still names a model outright | no |
| `PORTAL_DEMO_ACCOUNTS` | the published demo accounts; **off unless set** — `1` for every desk, `students` for the student ones only | no |
| `PORTAL_OPEN_SIGN_IN` | the developer door (`POST /api/session`, a role and a handle, no code); off unless set — the test suite turns it on, `scripts/serve.py` refuses to start with it | no |
| `PORTAL_SECRET_KEY` | the server's own key (hex, ≥ 32 bytes) for seals and login counters; unset writes `outputs/secrets/server.key` once | no |
| `PORTAL_SESSION_IDLE_MINUTES` / `PORTAL_SESSION_MAX_HOURS` | session lifetime, 60 minutes idle and 12 hours at most by default | no |
| `PORTAL_RATE_LIMIT` / `PORTAL_RATE_LIMIT_SCALE` | per-device rate limits, on unless `0`; the scale raises every bucket for a room behind one address | no |
| `PORTAL_ALLOWED_HOSTS` | public host names the server answers to (a tunnel's); loopback and private addresses always | no |
| `PORTAL_FORWARDED_HEADER` | a client-address header set by a tunnel or proxy on this machine, e.g. `cf-connecting-ip` | no |
| `PORTAL_CORS_ORIGINS` | extra browser origins for a dev frontend served from elsewhere | no |
| `PORTAL_API_DOCS` | serve `/docs`, `/redoc` and `/openapi.json`; off unless `1` | no |
| `PORTAL_HOD_CAPACITY` | a limit on open forms per Head of Department; unset means no limit (the default) | no |

A variable already set in the shell beats the file, so a one-off run needs no
edit:

```bash
POLISH_LOCAL=off python demo_extraction.py
```

## Run

### The portals

Two terminals. The API serves both portals; the role you sign in as decides which
one you get.

```bash
uvicorn src.api.main:app --reload --host 0.0.0.0   # terminal 1
cd frontend && npm install && npm run dev -- --host 0.0.0.0   # terminal 2
```

**Facing people who are trying to break it** — a red-team session, or any network
you do not control — use the hardened launcher instead: one origin for the built
frontend and the API, https, no reload, no version banner. What it defends and what
an attacker gets back is in [`docs/security.md`](docs/security.md).

```bash
npm --prefix frontend run build
python scripts/make_tls_cert.py        # compare the fingerprint it prints on each device
python scripts/serve.py --tls          # https://<this-machine>:8443
```

`--host 0.0.0.0` on both is what lets a phone on the same wifi join. Vite prints a
Network address; open that on the handset. The browser derives the API address
from the page it was served, so no configuration is needed on the phone.

**Several people at once is the intended way to demonstrate this.** The session
token lives in `sessionStorage`, which is per tab, so every tab is an independent
sign-in — two students in one browser, a Head of Department in another, the
Category Incharge on a phone, all at the same time. One account holds one live
session: signing in to the same account again ends the older one, and its tab says
so. Queues poll every four seconds and only
re-render when something actually changed, so a submission appears on the
reviewer's screen without anyone reloading.

Measured with 20 students and 6 reviewers acting simultaneously: 88 requests per
second, queue reads at 6ms median and 15ms at the 95th percentile.

**Signing in** (`src/workflow/accounts.py`). One form for everybody: a University
registration number (a student's has 8 digits; a teacher's or a Head's is shorter,
such as 30648) and a password chosen for this portal. Nobody picks a desk - the
account decides which one opens: Student, Head of Department, Category Incharge,
Head of School, Coordinator of School or Internal Team. A login ID belongs to
exactly one account, so it names exactly one desk.

* **Students create their own account** under "Create an account": an 8-digit
  registration number and a password. Staff numbers are shorter, so no student can claim
  one before the Internal Team adds its holder.
* **Every other desk is added by the Internal Team** under People and access, which
  shows a one-time setup code once. The person chooses "Set up your account" on the
  sign-in page and uses the code to choose a password. Nobody can make themselves a
  Head of Department.
* **A forgotten password**: the Internal Team resets the account, which clears the
  password and issues a new setup code; the person uses it under "Forgot password?".
* Passwords are 8 to 128 characters, not the login ID, not one of the most common
  passwords, and stored only as a salted scrypt hash (N=2^15, r=8, p=3) with the cost
  written beside it. Five wrong tries from one device lock that device out of that ID
  for fifteen minutes; thirty from anywhere lock the ID until a reset. A setup code is
  shaped `EDU-XXXX-XXXX`, works once, and anything else typed into its box is refused
  before it is sent.

The first Internal Team account comes from the server's own terminal:
`python scripts/issue_access_code.py create --role admin --login-id team.lead
--name "Internal Team"` prints its setup code. At deployment the University connects
UMS sign-in in place of these accounts (design rules §2, rule 5, as changed on
24 September 2026).

**Demo accounts** are off unless the server is started with `PORTAL_DEMO_ACCOUNTS=1`
(every desk) or `=students` (the student desks only). Their setup codes are published
in `src/workflow/accounts.py`, so they prove nothing about who acted and are tagged
"demo account" wherever they appear; the first person to use one chooses its
password. Turn them off before the portal faces real people.

| Demo account | Login ID | Setup code |
|---|---|---|
| Student — Ishaan Sandhwar | `12416912` | `EDU-DEMO-0417` |
| Committee — Head of Department / Faculty Member | `hod.cse` / `faculty.cse` | `EDU-DEMO-HOD1` / `-FAC1` |
| Committee — a second Head of Department, for routing demos | `hod.eee` | `EDU-DEMO-HOD2` |
| Head of School — analytics across every department | `head.school` | `EDU-DEMO-HOS2` |
| Coordinator of School — the same analytics | `coord.school` | `EDU-DEMO-COS1` |
| Category Incharge, one per category | `incharge.nptel`, `incharge.grade`, `incharge.attendance`, … | `EDU-INCH-NPTL`, `-GRAD`, `-ATTN`, … |
| Internal Team | `team.admin` | `EDU-DEMO-TEAM` |

**Routing to a Head of Department.** A submitted nomination goes first to the
student's own Head of Department, who keeps it or sends it on with **Send to** - a
list of the Heads of Department who cover its subject (since 5 October 2026). For a
student with no Head of Department allocated it is routed (`src/routing/`): an admit
card or score card to the whole Committee, anything else by subject domain to the
best fit. There is no limit on how many one Head of Department holds unless
`PORTAL_HOD_CAPACITY` sets one.
Each Head of Department keeps domains, courses taught and their own benefit sentences
under **My routing profile**; the Internal Team sees the load, allocates each
student's own Head and can edit any profile under **Heads of Department and
routing**. With no profiles set up, the Committee works as one desk, as before.

A Committee member can narrow their queue to some categories - every Recognition of
Prior Learning first, or that and Grade Upgradation together - from the dropdown
above it, ticking as many as they like. It changes only what their own screen lists;
the queue the server sends is the same either way.

The Category Incharge's queue and nomination say which Committee member passed it
on, with their designation — "Passed by Dr. Neha Kapoor, Head of Department" — and
each ticked point says who confirmed it. The event log itself still holds handles
only; names are looked up from the accounts when a reviewer's screen needs them,
and a student's own screen names no reviewer.

**Analytics.** A Head of Department's **Analytics** tab counts their own department's
students; the Head of School and the Coordinator of School see every department, every
reviewer's workload and every student. Each has the master report and particular reports
(designed Excel, plain Excel, CSV) and an assistant that answers questions in English or
Hinglish - "CSE ke rejected NPTEL ka designed excel chahiye" - and hands back the file. A
Head of Department's page never puts a student's name beside an outcome. To see it full,
write a term of fictional nominations into a copy of the database first:
`python scripts/seed_demo_analytics.py --db copy.sqlite` (`--clear` removes them).

**Holds and notes.** A Head of Department can put an incomplete nomination **on hold**
with what to add and a deadline; it stays in their queue, the student is nudged, and it
comes back to them when sent. **Write it properly** turns a few typed words into the
message the student reads, which the reviewer checks before confirming.

**Measuring.** `python scripts/benchmark_assistant.py` compares the model's reading of
questions with the keyword rules; `python scripts/load_test.py` measures how many people
one server takes at once (design rules §6, Capacity).

Sign in three times, in three browser profiles or windows, to walk the chain:

| Sign in as | You get | You can |
|---|---|---|
| Student | Prepare, upload evidence, drafts | Save a draft, confirm and submit, reopen a returned one |
| Head of Department (Standing Committee) | The list of nominations sent to them | Recommend to the Category Incharge, hold for a missing document, return with a reason, or not recommend |
| Category Incharge | Only what the Committee passed on, in the one category they hold | Accept, reject, or return with a reason; download the decision sheet |
| Head of School | A page of their own; the oversight portal is built next | Nothing in the nomination workflow |
| Internal Team | The benefit catalogue, verification methods, people and access | Add, update and remove benefits; approve discovered methods; add people, reset passwords, disable accounts |

A nomination the Committee returns stops there. It is absent from the Category
Incharge's queue, unreachable by id, and refused if requested anyway — enforced by
the query and the transition table, not by a screen declining to draw it.

Everything is stored in `outputs/nominations.sqlite`, which is gitignored. Delete
the file to start a demo clean.

### The command-line demos

```bash
python demo_eligibility.py      # Stage B: three worked scenarios, full text report
python demo_extraction.py       # Stage A: routing and cost on synthetic documents
python demo_extraction.py data/raw       # ...or on real documents you supply
python demo_mapping.py          # Stage C: the three mandatory baselines
python demo_agent.py            # Stage E: one run, every step traced
python demo_agent.py --benchmark         # planners compared on the same scenarios
pytest                          # 2,703 tests
```

### Training

```bash
python scripts/train_doctype.py                 # Stage A1: every candidate, full report
python scripts/train_doctype.py --quick         # smoke test, seconds, no GPU
python scripts/train_doctype.py --no-embedding  # skip the GPU model

python scripts/train_retriever.py               # Stage C: all four retrievers + fine-tune
python scripts/benchmark_planners.py            # Stage E: every cached planner model
python scripts/benchmark_planners.py --deterministic-only
```

One run writes four things: the winning model to `outputs/checkpoints/`, its card
to `docs/model-card-doctype.md`, the metric tables to `outputs/reports/`, and a
run record - git SHA, seed, device, library versions, config, metrics, baselines -
to `outputs/runs/`. Nothing is printed and then lost.

Stage A picks the checkpoint up on its own. `DOCTYPE_MODEL=off` pins it back to
the phrase table, which is how the difference is demonstrated rather than
described.

### In one container

```bash
docker compose up --build       # then open http://localhost:8000
```

The container serves the API and both portals on one port, so there is no second
terminal and no Vite. A phone on the same wifi reaches it at the host's address.

### On phones

The portals are built mobile first: one column by default, a second only once it
fits, 44px minimum tap targets, and 16px inputs so iOS Safari does not zoom the
page on focus. Nothing scrolls sideways. The University runs Android and iOS apps
beside the UMS website, so a student meeting this on a phone is the ordinary case
rather than the degraded one.

### The web application

Two processes. The API wraps the domain modules; the front end is a Vite + React +
TypeScript app that talks to it.

```bash
uvicorn src.api.main:app --reload    # http://127.0.0.1:8000  (OpenAPI at /docs)

cd frontend && npm install && npm run dev    # http://localhost:5173
```

The API is read-only by construction: no PUT, no DELETE, no PATCH, and no route
named submit, approve, reject or decide. `tests/test_api.py::TestHardRules` asserts
that against the generated OpenAPI schema, so a write endpoint cannot be added
without a test failing.

Programmatic use:

```python
from src.eligibility.engine import evaluate_all
from src.eligibility.report import render_summary
from src.schemas import Achievement, Category, StudentProfile

profile = StudentProfile(
    student_id="anon-0001",          # pseudonymous - never a registration number
    cgpa=8.42,
    attendance_excluding_bonus=88.0,
    attendance_excluding_bonus_and_duty_leave=84.0,
    year_of_study=3,
)
achievement = Achievement(
    category=Category.NPTEL_MOOC,
    seeks_full_course_equivalence=True,
)
print(render_summary(evaluate_all(profile, achievement)))
```

`evaluate_all` runs every documented category, not only the one claimed, so a student
sees benefits they did not think to ask about.

## Layout

```
config.py                 every path, seed and hyperparameter, in one place
src/
  schemas.py              shared dataclasses for every stage
  eligibility/
    constants.py          published thresholds, transcribed from the guide
    rules.py              one function per category
    engine.py             status resolution, sanity bounds
    report.py             plain-text rendering
  documents/
    checklist.py          per-category packet contents, each entry with provenance
    report.py             plain-text rendering
  agent/
    tools.py              the seven tools; none of them submits or approves
    state.py              explicit state, carried across steps
    planner.py            deterministic planner, and a local model planner
    loop.py               the loop, and the three refusals that constrain a planner
    evaluate.py           task-level scoring: completion, correctness, step count
  extraction/
    schema.py             the fixed field set, closed by construction
    security.py           magic bytes, injection defence, bounds, PII redaction
    unpacking.py          what a PDF may unpack to, measured before any reader opens it
    pdfium_guard.py       the only way to PDFium: one file at a time, to a helper process
    pdfium_helper.py      that process's program; draws pages, reads links, imports nothing here
    process_limits.py     the helper's memory limit, set from outside it (a Windows job)
    cache.py              content-addressed; stores results, never documents
    registry.py           known provider layouts, read by pattern for nothing
    ocr.py                scans read locally; never leaves the machine
    pipeline.py           the cascade, cheapest route first, every route local
    providers.py          the one shape a local model's answer takes
  admin/
    models.py             a benefit record, its provenance, and what a change must satisfy
    store.py              CRUD over the catalogue, audited in the same transaction
    seeds.py              what the panel opens with, derived from the encoded criteria
  api/
    admin.py              the panel's routes; every one requires the admin role
    main.py               FastAPI routes; one /api/prepare call fills every panel
    models.py             request validation, converting inward to the dataclasses
    serialize.py          dataclasses to JSON, adding no field the engine did not set
  committee/
    review.py             the generated review worklist - no decision field, ever
  models/
    doctype/
      dataset.py          generated pages, the template groups, the OCR noise model
      baseline.py         the phrase table, as an estimator, so the baseline is fair
      train.py            TF-IDF and embedding classifiers; both abstain
      hybrid.py           the two orders of consulting model and phrase table
      evaluate.py         macro P/R/F1, confusion, the noise sweep, grouped CV
      infer.py            the only place Stage A touches the model, and its fallbacks
  mlops/
    tracking.py           a run record per experiment; the data-provenance gate
    registry.py           checkpoints with model cards, verified on load
  mapping/
    corpus.py             course records, validation, coverage gate
    achievements.py       the query side, with verifiability recorded
    labels.py             append-only graded relevance judgements
    retrieval.py          random, TF-IDF and zero-shot encoder baselines
    stand_in.py           the generated corpus, and the paraphrase barrier
    finetune.py           hard-negative mining and the contrastive fine-tune
    rerank.py             the cross-encoder second stage, over the top candidates
    evaluate.py           P@1, Recall@k, MRR, nDCG@k + the reportability gate
tests/                    2,703 tests; fixtures/ holds the synthetic corpus and labels
docs/design-rules.md      the constraints this system is built to; code cites these
docs/data_gaps.md         what the guide does not publish, and what has been requested
demo_eligibility.py       Stage B worked scenarios
demo_extraction.py        Stage A routing and cost
demo_mapping.py           Stage C baseline comparison
demo_agent.py             Stage E trace and planner benchmark
scripts/train_doctype.py  trains Stage A1, writes the checkpoint, card and report
scripts/train_retriever.py  Stage C baselines and the bi-encoder fine-tune
scripts/benchmark_planners.py  Stage E planners, scored and recorded
outputs/runs/             one JSON record per experiment, plus a CSV index
outputs/reports/          the rendered metric tables
docs/model-card-doctype.md  what the classifier is for, and what it is not for
Dockerfile, compose.yaml  one container, one port, API and both portals
frontend/                 Vite + React + TypeScript client
  src/styles/tokens.css   the palette; the accent is reserved for what is unknown
  src/components/Glyph.tsx   the four-state glyph grammar
  src/components/Ledger.tsx  the criteria ledger and its evaluation sweep
```

## The admin panel: the internal team's benefit catalogue

Sign in as **Internal Team** for a tab per category plus an "All" tab, and add,
update and delete against whichever is open. Requested by the Division so the
catalogue stops being a developer's job: a revised slab used to mean editing
`src/eligibility/constants.py` and redeploying.

Three things it does that a plain CRUD screen would not.

**Every row says where it came from.** `Published` means transcribed from the
Manual or the Cheat Sheet and names the section; `Team entry` means somebody added
it here. A row marked published while naming no document is flagged on screen —
that is the shape a mistake takes in a panel like this, where typing a rule can
quietly give it the authority of the printed page. Design rules §13 says the guide is
the source of truth and a rule that is not in it must be flagged rather than
invented; this is that rule at the point of entry.

**Delete retires, and says so.** A nomination submitted last term was submitted
against the catalogue as it stood then. Dropping the row would leave it pointing
at nothing and erase the record of what the University offered. The row leaves
every listing, "Show retired" brings it back, and the confirm step states that
rather than implying a destruction that does not happen.

**Empty categories explain themselves.** Seeding fills nine categories with 22
benefits from the published criteria. Social Media Presence, Co-curricular and
Earn Extra Credits stay empty because nothing has ever been published about them,
and their tabs carry that reason instead of reading as work nobody got to.

Every change is audited per field — who, when, from what to what, and why — against
a role and a pseudonymous handle, never a person.

**What it is not.** It maintains this system's own description of the scheme. It
writes nothing to UMS and reads nothing from it, and it grants nothing to any
student: whether someone qualifies stays with the rule engine and the committee.

**People and access**, further down the same panel, is who may sign in. Add a person
with their desk, a designation for Committee members (Head of School, Head of
Department or Faculty Member — the Category Incharge reads it), a department, and
for an Incharge the one category they hold. The system generates the code and shows
it once. A desk never changes on an account: someone moving desk gets a new one, so
the history of what they decided keeps meaning what it meant. Issuing a new code or
disabling an account signs the person out at once; every change is audited.

Authorisation is on the routes. A student, a Committee member or the Head of
School gets a 403 from the server, not a blank screen from React —
`tests/test_admin.py` asserts it for all three.

## Document checklists

The guide publishes document lists unevenly: Duty Leave's is written out in full, most
categories are covered only by a general description of the evidence packet, and the
prescribed forms have been requested but not received. Every checklist entry therefore
carries its provenance.

| Provenance | Meaning |
|---|---|
| `PUBLISHED` | named in the guide |
| `DERIVED` | follows necessarily from a published criterion — the 80G certificate is derived, because Stage B already checks 80G registration |
| `PROVISIONAL` | a reasonable expectation the guide does not state; flagged, and never shown to a student as firm |

A `DERIVED` entry must name the criterion it evidences or explain itself; a `PROVISIONAL`
entry must carry a caveat. Both are enforced by tests, which is how three entries that
had quietly claimed to be derived were caught.

`ChecklistResult.completeness_count` is the document-completeness feature Stage D
consumes as a tabular input.

## Stage C: nothing is a result until every input says so

The course catalogue and the UMS mapping table have been requested and have not arrived
(docs/data_gaps.md items 2 and 3). The retrieval pipeline is therefore built and tested
against synthetic fixtures, which creates an obvious hazard: a number measured on a
fixture looks exactly like a number measured on data.

Three gates close it. `CourseCorpus.coverage().is_metric_grade`,
`DescriptorSet.coverage().is_metric_grade` and `LabelSet.coverage().is_metric_grade` are
each false while their input is synthetic, thin or unverified, and
`RetrievalReport.is_reportable` is their conjunction. `render_report` prints
**"Reportable: NO"** with the reasons, so a figure cannot be lifted out of a console log
by accident. Two tests fail if any of this is loosened.

The same rule applies to labels: an LLM-proposed label that no human has verified never
enters an evaluation split. Scoring a retriever against labels a model wrote measures
agreement with a model, not agreement with the committee. A cheap model may *generate*
candidate labels - that is a stated cost-optimisation - but a human verifies before they
count.

Three baselines are reported for every retrieval claim: random ranking, TF-IDF, and
zero-shot embeddings. Random is not a formality - it fixes the chance floor, and on a
small corpus it is what reveals that a respectable-looking Recall@10 is not respectable
at all.

### The task had to exist before it could be measured

The eight-course fixture scored TF-IDF and the zero-shot encoder at P@1 = 1.000 each.
That is not a strong result, it is an absent one: eight courses cannot separate two
methods. `src/mapping/stand_in.py` generates 60 stand-in courses across 10 subject
areas so the comparison has somewhere to happen. Every record is `synthetic` and every
code is `SYN-*`, so all three gates stay shut and the table still prints
**"Reportable: NO"** - a bigger synthetic corpus is not a smaller real one.

The design that makes it a task rather than a lookup is that **query and document
vocabulary are disjoint**. A syllabus says `dimensionality reduction`; an achievement
describing the same learning says `feature compression`. Two tests enforce it.

```bash
python scripts/train_retriever.py             # all four, on 30 held-out queries
python scripts/train_retriever.py --no-finetune
```

| retriever | P@1 | MRR | R@3 | R@10 |
|---|---|---|---|---|
| random | 0.000 | 0.051 | 0.050 | 0.183 |
| TF-IDF cosine | 0.133 | 0.301 | 0.311 | 0.733 |
| zero-shot MiniLM | 0.467 | 0.635 | 0.650 | 1.000 |
| **fine-tuned MiniLM** | **0.600** | **0.755** | **0.839** | **1.000** |

TF-IDF at 0.133 is the paraphrase barrier working - lexical overlap genuinely does not
solve this. The fine-tune uses hard negatives mined from the zero-shot retriever's own
top-20 errors, which is the semantically-adjacent-but-wrong failure the design calls
for, and it holds out whole *queries* rather than pairs so it cannot be scored on
something it was trained toward. The script asserts that and exits rather than reporting
if the split ever leaks.

What the number says: the pipeline can learn to bridge a vocabulary gap over a known
topic structure. What it does not say: that the mapping is academically right. That is
the Head of School's judgement and its ground truth is the UMS mapping table. Running
this against a real catalogue with these invented labels is refused outright.

### The second stage exists, and does not ship

`--rerank` trains a cross-encoder over the bi-encoder's top ten. It is off by default
because it was measured and it loses:

| queries | mean positive | mean negative | separation |
|---|---|---|---|
| trained on (90) | 0.869 | 0.211 | **+0.658** |
| held out (30) | 0.304 | 0.341 | **-0.037** |

It learns the training queries almost perfectly and transfers nothing — held-out P@1
drops from 0.600 to 0.200. Ninety distinct queries is not a training set for a
cross-encoder. design rules §3 says a stage that does not beat the simpler method is a
negative result to report and the simpler method is what to recommend, so the
bi-encoder alone ships and the code stays for the day the UMS mapping table supplies
real pairs.

Recall@10 is 1.000 with and without it, which is the check that the pipeline is wired
correctly: reranking reorders a fixed candidate set, so recall at the window depth
cannot move. `tests/test_rerank.py` asserts that rather than trusting it.

## Stage A: the cheapest route that works

A document is tried against four routes in order, and the first that fills the schema
wins:

    cache → known layout → PDF text layer → local OCR

All four are free and run on this machine. A scan that OCR cannot read is flagged for a
person to read; nothing is sent anywhere. The route taken is recorded on every
extraction, so the split is measured rather than asserted — `demo_extraction.py` prints
it for whatever documents it is pointed at.

The known-layout registry gives the system a property worth reporting: **cost per
document falls as usage grows.** Once a provider's template is described, every
certificate of that kind is read for nothing, forever.

Three defences are worth naming because they are structural rather than filters. Uploads
are identified by **magic bytes, never the extension**. Extraction output is
**schema-constrained**, so a document cannot cause a field to exist. And a document
containing text addressed to its reader has **every value held for confirmation** — not
just flagged, because a pattern looking for "stipend" will read the number straight out
of the sentence telling the system what to set the stipend to. That case is in
`tests/test_extraction.py::TestPromptInjection`.

A fourth is about what a file costs to read rather than what it says. A PDF's streams are
**unpacked once under a ceiling before either PDF reader opens the file**, because ten
megabytes of zeros are ten gigabytes once unpacked and neither reader stops that on its own;
a file past a limit is refused in a sentence that says what to send instead. And PDFium, which
draws pages for OCR and QR codes, **runs in a process of its own under a clock and a memory
limit**, because a page can ask it for work no measuring sees and nothing can stop it from
inside the server. The limits, the real files they were set against and what they do not cover
are in design rules §5, and the cases are in `tests/test_unpacking.py` and
`tests/test_pdfium_helper.py`.

## Stage A1: what each page of the packet is

A nomination arrives as one merged PDF. Everything downstream - which fields to
read, which checklist entry a page satisfies, which issuer to build a verification
address for - depends on knowing which page is which. That decision used to be a
table of about a dozen marker phrases. It is now a trained 13-way classifier, with
the phrase table kept as its fallback and as the baseline it is measured against.

**The split is the experiment.** Pages are generated from templates, so a random
train/test split lets the model see the same wording twice and scores it at macro
F1 **1.000**. Holding out whole templates - phrasings the model has never read -
scores the same model at **0.639**. Both rows stay in the report so the gap is
visible rather than assumed away, and the grouped split is enforced by a test.

On 1,148 held-out pages from templates no model saw:

| model | macro F1 | abstains |
|---|---|---|
| keyword phrase table (previous behaviour) | 0.394 | 0.609 |
| TF-IDF + logistic regression | 0.639 | 0.341 |
| MiniLM embeddings + logistic regression | 0.888 | 0.107 |
| **MiniLM + phrase-table hybrid** | **0.916** | 0.071 |

The phrase table's ceiling is structural: it can emit 8 of the 13 classes, so five
are automatic misses however a page is worded.

**It abstains rather than guesses.** Below its confidence floor the answer is
`unrecognised`. A wrong type silently removes a checklist requirement a student
never sees; an abstention leaves the requirement standing and costs a reviewer one
glance. The two errors are not interchangeable, which is the same argument that
descoped the integrity classifier.

**It degrades the way OCR does.** The noise model reproduces the damage actually
observed - glyph confusions, and the inserted space that once made a correct roll
number unlookupable - rather than random character replacement. At 20% damage the
classifier holds macro F1 0.591 where the phrase table falls to 0.099: one
confused glyph inside "has successfully completed" and a marker is simply gone.

**Every figure here is on generated pages** and is gated as not reportable, for
the same reason Stage C's are. The sample packets have been requested and have not
arrived.

## Stage E: the agent plans, the loop constrains

The agent receives a goal and plans across the other stages. It has seven tools, none of
which submits, approves, or writes anywhere, and the only exit from the loop hands the
draft to a person.

The loop never trusts the planner's choice. An invented tool, a tool called before its
inputs exist, and a repeated tool are each refused and reported back, so the worst a bad
choice can do is spend one of eight steps. That is what makes a small local model safe to
put in the planner's seat.

Two planners implement the same interface. The **deterministic planner** walks the
dependency order, needs no model, and completes every scenario — it is the baseline any
model planner has to beat before its complexity is justified (design rules, section 6).
The **local planner** puts a small instruct model in the same seat, running in 4-bit on
the machine the documents were uploaded to.

Nothing in the planner is tuned to one model family: each model is prompted through its
own chat template and read through the same parser, and a model that ships no template
falls back to a plain prompt. `demo_agent.py --benchmark` scores every model on the same
scenarios, so "it works on any local model" is a table rather than a claim.

## The committee worklist

The committee's problem is not that decisions are hard. It is that finding the
information takes longer than making the decision - every nomination arrives as a
merged PDF that has to be read end to end first.

So `src/committee/review.py` does not hand a reviewer a standard checklist. It
generates one from what the system found: every flag raised, every criterion left
open, every document missing or resting on an unpublished expectation. A clean
packet produces a short list; a messy one produces a long list with each item
naming what caused it and where to look.

There is no approve, reject, or decision field in that module, in its JSON, or in
the interface that renders it - and `tests/test_review.py::TestHardRules` reads
every string the module can emit to keep it that way. Ticking an item is the
reviewer's own working note. It stays in their browser, records no decision, and
the worklist ends by pointing at UMS, where decisions were always recorded.

## Four states, not two

| Status | Meaning |
|---|---|
| `ELIGIBLE` | every gating criterion is satisfied |
| `NOT_YET_ELIGIBLE` | at least one criterion is unmet, with the gap quantified |
| `INDETERMINATE` | nothing is unmet, but an input is missing |
| `CRITERIA_PENDING` | the category publishes no criteria to check against |

`INDETERMINATE` exists so that a missing input can never become a rejection. `UNMET`
outranks `UNKNOWN` so a real gap is never hidden behind a missing one.

**A nomination that misses a published bar is not sent (since 26 September 2026).** Asked
for by the supervising faculty: a student whose CGPA is below a category's floor - or who
misses any other bar the Manual publishes without discretion - cannot save or send a
nomination under it, and is told which bar, their own figure and what it needs. The tile
for that category says so before anything is uploaded, Save is off in the form, and the
server refuses the send (`src/eligibility/gate.py`, design rules §2 rule 7 and §3 Stage B).
Where the Manual leaves room - an internship of outstanding quality below 6.0, attendance
measured at the end of the term - the student is warned and nothing is stopped. The check
reads the standing the student states until the University's record is read instead.

## Known contradictions in the source guide

The engine surfaces these rather than resolving them by assumption:

- **Revenue Generation attendance relaxation** — two tables in the guide give different
  thresholds (the prose benefit table vs Student-Centric Revenue Generation
  Policy-26271). Flagged on every evaluation that supplies an amount.
- **Overlapping revenue slabs** — ₹10,000 falls in two published slabs, and any amount
  from ₹50,000 falls in two more. Whether the benefits are cumulative or alternative is
  not stated. All matching slabs are reported and the overlap is flagged.
- **Category count** — the portal lists 13 categories, the guide's text says 11 and
  details 10. The three undocumented categories return `CRITERIA_PENDING`. No criteria
  are invented for them.

See `docs/data_gaps.md`.

## Data handling

`data/`, `outputs/`, and all document formats are gitignored before any file is added.
No institutional data, sample document, or extracted PII belongs in this repository.
CGPA and attendance are carried as exact values only inside Stage B, which needs them to
compare against thresholds; anything persisted is banded first. Nothing is sent to a
third-party AI service.

## Author

Ishaan, Reg. 12416912, B.Tech CSE (AI & ML).
