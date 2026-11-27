<p align="center">
  <img src="docs/readme/banner.svg" alt="EDU Revolution nomination assistant: it prepares the claim, people decide" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/FastAPI-0.141-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI 0.141">
  <img src="https://img.shields.io/badge/React-19-20232A?style=flat-square&logo=react&logoColor=61DAFB" alt="React 19">
  <img src="https://img.shields.io/badge/TypeScript-6-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript 6">
  <img src="https://img.shields.io/badge/PyTorch-2.13%20CUDA-EE4C2C?style=flat-square&logo=pytorch&logoColor=white" alt="PyTorch 2.13 CUDA">
  <img src="https://img.shields.io/badge/Qwen-local%2C%204--bit-7C3AED?style=flat-square" alt="Qwen, local, 4-bit">
  <img src="https://img.shields.io/badge/LangGraph-1.2-1C3C3C?style=flat-square" alt="LangGraph 1.2">
  <img src="https://img.shields.io/badge/Playwright-1.63-2EAD33?style=flat-square&logo=playwright&logoColor=white" alt="Playwright 1.63">
</p>

<p align="center">
  <b>Turns a student's certificates, offer letters and score cards into a checked, complete nomination,<br>
  routes it through six desks, and runs every model on one 4 GB laptop GPU. It never approves anything.</b><br>
  Agentic AI for academic benefit nomination · EDU Revolution, Division of Academic Affairs, Lovely Professional University
</p>

<p align="center">
  <a href="#-how-it-works">How it works</a> ·
  <a href="#-rules-the-code-cannot-break">Hard rules</a> ·
  <a href="#-the-portal">Screens</a> ·
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-results">Results</a> ·
  <a href="#-honest-limits">Limits</a> ·
  <a href="docs/design-rules.md">Design rules</a>
</p>

<p align="center">
  <img src="docs/readme/stats.svg" alt="2,770 tests passing; 0 calls to a hosted AI service; 21 certificate issuers with a check route; page-type F1 0.916 against a 0.394 baseline on synthetic pages; 1,700 queue reads a second on 4 workers on one laptop; 6 desks behind one sign-in form" width="100%">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/claim-form-dark.webp">
    <img src="docs/readme/claim-form-light.webp" alt="The student's claim form for an NPTEL course: title, description, stated standing, the benefit asked for, and the six documents to upload, each with its own Upload button" width="100%">
  </picture><br>
  <sub>The student's claim form for NPTEL / Proctored MOOC, from a fresh database. The standing shown is what the student states; UMS is not connected yet.</sub>
</p>

## 💡 The problem

EDU Revolution lets a student turn an achievement (a certification, an internship, a project, revenue, community service) into an academic benefit: course equivalence, a grade upgrade, CA relaxation, attendance benefit or duty leave. Three things get in the way.

| Friction | What it looks like today | What this system does |
|---|---|---|
| **Manual evidence review** | Every nomination carries a merged PDF. The Standing Committee reads all of it by hand, one submission at a time. | Reads every page locally, types it, checks the issuer, and builds a short review list of what actually needs a person. |
| **Unpredictable rules** | The criteria live in a 36-page Manual. A student cannot tell in advance whether they clear a bar. | Checks every published bar before anything is saved, and says which bar, the student's figure and what it needs. |
| **Outcome uncertainty** | Two approval stages, no published timeline, no appeal. | Shows the student where the nomination is, who holds it, and what was asked for. |

The student confirms and submits. **Every decision stays with the Standing Committee and the Category Incharge.**

## ✨ What makes it different

<table>
  <tr>
    <td width="50%" valign="top"><h4>🔒 It cannot approve anything</h4>
      The transition table has no route from the Committee to <code>accepted</code>, and no route to the Category Incharge except through the Committee. Tests read every string the engine, the review list and the API can emit.</td>
    <td width="50%" valign="top"><h4>💻 Nothing goes to a hosted AI service</h4>
      OCR, the page classifier, the course retriever and the Qwen model all run on the machine the file was uploaded to. The local model tier is picked from the GPU's memory, from a 3B model on 4 GB to a 27B model on a lab card.</td>
  </tr>
  <tr>
    <td valign="top"><h4>🔍 It checks with the issuer</h4>
      21 issuers have a check route: a QR code, an ID lookup, the issuer's own page opened and read for the holder's name, or Oracle's share mail. A LangGraph agent finds the checking page of an issuer it does not know, and a person approves the method before it is used.</td>
    <td valign="top"><h4>🚩 Flags, never verdicts</h4>
      An AI-tool label inside the file (C2PA), a holder name that differs between documents, or active content in a PDF is reported on the document, with the innocent reading beside it. The words "fake" and "forged" are never output.</td>
  </tr>
  <tr>
    <td valign="top"><h4>📏 The Manual's bars, as rules</h4>
      Eligibility is a rule engine, not a model: the thresholds are published and exact, so a model could only add error. A nomination that misses a bar with no discretion is not saved; where the Manual leaves room, the student is only warned.</td>
    <td valign="top"><h4>📱 Built for a phone and a crowd</h4>
      One column first, 44 px tap targets, 16 px inputs. Measured at 100 students uploading at once on the laptop: no page freezes, and students past the GPU's pace are told to try again in a minute.</td>
  </tr>
</table>

## 🧩 How it works

<p align="center">
  <img src="docs/readme/architecture.svg" alt="Three bands. Read, on this machine: check the file, read it locally, type each page. Check, before the student sends: issuer check, eligibility, packet checklist, student confirms. Decide, people only: Standing Committee, Category Incharge, and the oversight desks." width="100%">
</p>

Reading comes first because everything else depends on knowing what each page is. Checking happens before the student sends, so a reviewer opens a nomination that is already complete. Deciding is the only band with people in every box, and the code gives it no automatic step.

**One nomination's life.** Every arrow below is a row in `ALLOWED` (`src/workflow/models.py`). Anything not in that table cannot happen.

```mermaid
flowchart LR
    D([Draft]) -->|student sends| C[Standing Committee]
    C -->|recommends| I[Category Incharge]
    I -->|accepts| A([Accepted])
    C -->|holds, with a deadline| H([On hold])
    H -->|student adds what was asked| C
    C & H & I -.->|return, with a reason| R([Returned])
    R -.->|student reopens| D
    C & H & I -.->|reject, with a reason| X([Rejected])
```

A return says "fix this and send it again"; a rejection settles the claim. The Committee can also extend a hold's deadline. A deadline passing moves nothing on its own: the Committee decides. There is no arrow from the Committee to Accepted.

<details>
<summary><b>The stages, and what is built</b></summary>

| Stage | What it does | Method | Status |
|---|---|---|---|
| A | Read each document | cache, known layout, PDF text layer, local OCR, then the local model reader | built |
| A1 | Say what each page is | MiniLM classifier, phrase table as fallback and baseline | built; trained on generated pages |
| A2 | Evidence integrity | flags with evidence: AI-tool labels, names that differ, active PDF content | built as flags; never a verdict |
| A3 | Credential research | UMS MOOC list, then a researched catalogue, then web pages read by the local model | built; off unless `CREDENTIAL_RESEARCH=1` |
| | Issuer check | 21 issuers: public page, browser-driven search form, share mail; discovery agent for the rest | built; gates off by default |
| B | Eligibility | rule engine, no ML by design; the send gate on published bars | built |
| | Document checklists | per category, each entry labelled published, derived or provisional | built |
| C | Course mapping | bi-encoder retrieval, fine-tuned with hard negatives | built and measured on stand-in data; not shown to reviewers (the Committee picks the course) |
| D | Approval prediction | supervised classification and calibration | not built: needs real decisions |
| E | Agentic orchestration | tool loop with explicit state and three refusals | built; runs in `demo_agent.py`, not in the portal |

The agent the portal does run is the discovery agent (`src/discovery/graph.py`): a LangGraph `StateGraph` that inspects an issuer's page, writes a checking method, tests it in a sandbox against a real identifier, and saves it as a candidate. Nothing it finds is used until the Internal Team approves it.

</details>

## 🔒 Rules the code cannot break

These come from `docs/design-rules.md` §2. They are constraints, not settings.

| Rule | How the code holds it |
|---|---|
| Never approves, rejects or grants | No transition from the Committee to `accepted`; the Internal Team role has no transition at all. `tests/test_api.py::TestHardRules` |
| Never a verdict on authenticity | Flags carry what was observed and the innocent explanation. `TestHardRules` in `test_eligibility.py`, `test_review.py`, `test_extraction.py` read every string |
| Never submits | Only the `student` role holds `submit`, from `draft` or `on_hold` |
| Never writes to UMS | No UMS client exists. Write routes are an allowlist; a new one fails `TestHardRules` until someone names it |
| Never collects UMS credentials | The portal keeps its own accounts: salted scrypt hashes, never logged. UMS sign-in is the University's to connect (rule 5, changed 24 Sep 2026) |
| Every terminal action is confirmed by a person | Accept, reject and return need an explicit confirmation and, except accept, a reason |
| Guidance, not discouragement | A missed published bar stops the save and says what it needs; anything with discretion only warns (rule 7, changed 26 Sep 2026). `tests/test_gate.py::TestWording` |
| Flags attach to documents, not people | The name check names the two documents, never the student. `tests/test_names.py` |

## 📸 The portal

<table>
  <tr>
    <td width="50%" align="center"><img src="docs/readme/sign-in.webp" alt="Sign-in page: registration number and password, with Create account for students and Set up account for staff"></td>
    <td width="50%" align="center"><img src="docs/readme/benefit-catalogue.webp" alt="Internal Team benefit catalogue: 30 benefits from the Manual, each card marked Published with its category and source"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>One sign-in form for every desk.</b> The account decides which desk opens.</sub></td>
    <td align="center"><sub><b>Internal Team catalogue.</b> 30 benefits filled from the Manual, each with its source.</sub></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/readme/student-start.webp" alt="Student start page: drop a document to have its category suggested, or choose one of six common categories"></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><sub><b>Student start.</b> Drop a document and its category is suggested, or pick one of the six most common.</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/readme/phone-claim.webp" alt="The NPTEL claim form at phone width, one column, with Save as draft fixed at the bottom" width="260"></td>
    <td valign="middle"><b>Phone width (390 px).</b> The same claim form in one column. The University runs Android and iOS apps beside the UMS website, so a student on a phone is the ordinary case. Every screen is laid out for one column first, with 44 px tap targets and 16 px inputs so iOS Safari does not zoom on focus. Nothing scrolls sideways.</td>
  </tr>
</table>

<sub>All screenshots come from a fresh database with no student data. Reviewer desks are not pictured, because they show students' nominations.</sub>

| Desk | Sees | Can |
|---|---|---|
| Student | Prepare, upload, drafts, where each nomination is | Save a draft, verify a document, confirm and send, reopen a returned one |
| Head of Department (Standing Committee) | Nominations routed to them; a category filter | Recommend, hold with a deadline, return, reject; pick the course and its extent; send to another Head |
| Category Incharge | Only what the Committee passed on, in the one category held | Accept, return or reject; download the decision sheet |
| Head of School, Coordinator of School | Analytics across every department, reviewer workload | Reports (designed Excel, plain Excel, CSV) and an assistant that answers in English or Hinglish |
| Internal Team | Benefit catalogue, people and access, routing, verification methods, security log | Add and retire benefits, issue setup codes, approve discovered methods |

## 🚀 Quick start

```bash
git clone https://github.com/ishaan-sandhwar/edurev-nomination-assistant.git
cd edurev-nomination-assistant
py -m venv .venv && .venv\Scripts\activate        # Windows; on Linux: python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cu130
npm --prefix frontend install && npm --prefix frontend run build
python scripts/issue_access_code.py create --role admin --login-id team.lead --name "Internal Team"
python scripts/serve.py --port 8000                # open http://localhost:8000
```

The `create` command prints a one-time setup code for the first Internal Team account; use it under **Set up account**. Students create their own accounts. No API key is needed, and every variable in `.env.example` has a working default. `torch` must come from the CUDA index, or pip installs the CPU wheel and the local model runs without the GPU.

<details>
<summary><b>🎬 A five-minute demonstration, desk by desk</b></summary>

Start on a **fresh** database with the demo desks on: `PORTAL_DEMO_ACCOUNTS=1 python scripts/serve.py`. Demo setup codes are published, so never use them on a server other people can reach (see the warning under Running it for real people). Each browser tab is its own sign-in, so open one tab per desk.

1. **Student.** Set up account `12416912` with `EDU-DEMO-0417`. Drop a certificate on the start page. The category is suggested, the checklist row fills, and the issuer check runs. Write a note, press **Put it into English**, confirm, save and send.
2. **Head of Department.** Set up `hod.cse` with `EDU-DEMO-HOD1`. Open the nomination: one page with the review points, the issuer's page and the student's note. Recommend it, or hold it with a deadline.
3. **Category Incharge.** Set up `incharge.nptel` with `EDU-INCH-NPTL` (one Incharge per category). Accept, and download the decision sheet.
4. **Head of School.** Set up `head.school` with `EDU-DEMO-HOS2`. Open **Analytics**, and ask the assistant for a report.
5. **Internal Team.** Set up `team.admin` with `EDU-DEMO-TEAM`. Look at **Security log** and **People and access**.

</details>

<details>
<summary><b>Running it for real people: tunnel, phones, red-team, container</b></summary>

> [!WARNING]
> Before the portal faces anyone else, run `python scripts/issue_access_code.py close-demo`. It disables every demo desk nobody has opened and withdraws its published code. `serve.py` refuses to start behind a public host name while such a desk is open.

**Behind a tunnel** (faculty on another network, or a shared GPU server such as JupyterHub, where the `/proxy/<port>/` path does not load the portal):

```bash
cloudflared tunnel --no-autoupdate --protocol http2 --url http://localhost:8000
python scripts/serve.py --port 8000 --host 127.0.0.1 --forwarded-header cf-connecting-ip --allowed-host "*.trycloudflare.com"
```

`--host 127.0.0.1` keeps the port off the shared network. `--forwarded-header` makes rate limits count the real client, not the tunnel. HTTP/2 runs over TCP, which survived a campus network that dropped QUIC every 15 to 35 minutes. Build the UI first (`npm --prefix frontend run build`): `serve.py` serves whatever `frontend/dist` holds, however old.

**Red-team session.** `python scripts/make_tls_cert.py`, then `python scripts/serve.py --tls` (https on 8443, no reload, no version banner). What it defends is in [`docs/security.md`](docs/security.md).

**Phones on the same wifi.** `serve.py` listens on `0.0.0.0` by default; open the laptop's address on the handset.

**Development.** `uvicorn src.api.main:app --reload --host 0.0.0.0` and `npm --prefix frontend run dev -- --host 0.0.0.0`. Only one API fits the 4 GB GPU, so stop the dev API before starting `serve.py`.

**One container.** `docker compose up --build`, then http://localhost:8000.

**Exact versions.** `pip install --require-hashes -r requirements.lock --extra-index-url https://download.pytorch.org/whl/cu130` installs the versions last tested, hash-checked (Windows, Python 3.13). On another platform, install from `requirements.txt`, run the tests, then `python scripts/lock_requirements.py`.

</details>

## 📊 Results

> [!IMPORTANT]
> Every model figure below is measured on **generated** pages and a **stand-in** course list. The University's sample packets and course catalogue have been requested and have not arrived (`docs/data_gaps.md`). Each report prints `Reportable: NO` until real data replaces the fixtures, and two tests fail if that gate is loosened.

**Page typing (Stage A1)** · `python scripts/train_doctype.py` · 1,148 held-out pages from 26 templates no model saw

| Model | Macro F1 | | Abstains |
|---|---|---|---|
| Keyword phrase table (before) | 0.394 | `████` | 0.609 |
| TF-IDF + logistic regression | 0.639 | `██████` | 0.341 |
| MiniLM embeddings + logistic regression | 0.888 | `█████████` | 0.107 |
| **MiniLM + phrase-table hybrid (ships)** | **0.916** | `█████████` | 0.071 |

The split is the experiment. A random split lets the model see the same wording twice and scores TF-IDF at **1.000**; holding out whole templates scores it at **0.639**. Both rows stay in `outputs/reports/doctype.md`. The phrase table can emit only 8 of the 13 classes, so five are misses however a page is worded.

**Course mapping (Stage C)** · `python scripts/train_retriever.py` · 60 stand-in courses, 30 held-out queries

| Retriever | P@1 | MRR | R@3 | R@10 |
|---|---|---|---|---|
| Random | 0.000 | 0.051 | 0.050 | 0.183 |
| TF-IDF cosine | 0.133 | 0.301 | 0.311 | 0.733 |
| Zero-shot MiniLM | 0.467 | 0.635 | 0.650 | 1.000 |
| **Fine-tuned MiniLM** | **0.600** | **0.755** | **0.839** | **1.000** |

Query and course vocabulary are kept disjoint on purpose (a syllabus says *dimensionality reduction*, an achievement says *feature compression*), so TF-IDF at 0.133 is the gap the task was built to have. Hard negatives come from the zero-shot model's own top-20 errors, and the split holds out whole queries.

<details>
<summary><b>Negative results kept on purpose</b></summary>

**The cross-encoder reranker loses, so it does not ship.** Trained over the bi-encoder's top ten:

| Queries | Mean positive | Mean negative | Separation |
|---|---|---|---|
| trained on (90) | 0.869 | 0.211 | **+0.658** |
| held out (30) | 0.304 | 0.341 | **-0.037** |

It learns the training queries and transfers nothing: held-out P@1 falls from 0.600 to 0.200. Ninety queries is not a training set for a cross-encoder. The code stays for the day the UMS mapping table supplies real pairs. Recall@10 is 1.000 with and without it, which `tests/test_rerank.py` asserts: reranking reorders a fixed candidate set.

**Under OCR damage** the classifier holds macro F1 0.591 at 20% damage, where the phrase table falls to 0.099. One confused glyph inside "has successfully completed" and a keyword is gone.

**Planners.** `demo_agent.py --benchmark` scores the deterministic planner against every cached local model on the same scenarios. The deterministic planner completes every scenario and is the baseline a model has to beat.

</details>

## 📈 Capacity

Measured with `scripts/load_test.py` on the development laptop (16 logical CPUs, RTX 3050 4 GB), load generators on the same machine. Full tables: design rules §6.

| Load | Result |
|---|---|
| Students' queue reads, one process | about 430 a second, median 240 ms (100 at once) |
| Same, four processes (`--workers 4`) | about **1,700 a second**, median 20 to 35 ms |
| Mixed load on four processes: students, reviewers, analytics | about 855 a second, 200 at once, no failures |
| 100 students uploading and sending at once, no model | all 100 sent in 27 s; reviewer queue median 0.1 s |
| 100 at once with the model on | 20 sent in 100 s, 80 told the server is busy; reviewer p95 0.3 s, no page frozen |

> [!NOTE]
> The GPU is the ceiling, not the web server. One model answer takes about 10 s on this card and a nomination asks for about three, so with every model feature on, the laptop serves about two students a minute at full quality. Past that, the note and title fall back to the student's own words. More GPU raises it; more web processes do not.

## 🚧 Honest limits

- **No real data has reached the models yet.** Every model figure above is on generated or stand-in data.
- **UMS is not connected.** A student can register any 8-digit number and state any name and standing. That is proven only once the University connects UMS sign-in.
- **Stage D (approval prediction) is not built.** It needs real decisions to learn from.
- **The issuer check covers 21 issuers, not the long tail.** A small company's offer letter or an NGO certificate has no issuer page to open. Those go to a person, with the reason shown.
- **Browser-driven search forms for some issuers have not been run against a real credential.** Every failure path ends in "could not check", never in "no record", so a broken form cannot report a real certificate as missing.
- **SQLite takes one write at a time.** Writes take milliseconds here, but a University-wide deployment should move to PostgreSQL.
- **The Manual contradicts itself in three places** (listed below). The engine reports each one instead of choosing.

## 📚 Reference

<details>
<summary><b>Environment variables</b></summary>

Nothing here is required. A variable set in the shell beats the `.env` file, so `POLISH_LOCAL=off python demo_extraction.py` needs no edit.

| Variable | What it does | Default |
|---|---|---|
| `NOMINATION_DB` | the database file | `outputs/nominations.sqlite` |
| `DOCUMENT_MODEL_READ` | the local model reads what patterns and OCR missed | off |
| `CREDENTIAL_RESEARCH` | look up a credential the catalogue does not know; web pages read by the **local** model | off |
| `LOCAL_MODEL_TIER` / `POLISH_MODEL` | force the hardware tier (`cpu`, `small-gpu`, `mid-gpu`, `large-gpu`, `lab-gpu`) or name a model | from GPU memory |
| `POLISH_LOCAL` / `POLISH_WARM` | the local model for notes and titles; load it at start | on / off |
| `AGENT_MODEL` | the Stage E local planner | `Qwen/Qwen2.5-3B-Instruct` |
| `VERIFICATION_LIVE_CHECK` | fetch the issuer's answer before the reviewer opens it | off |
| `VERIFICATION_BROWSER_CHECK` / `VERIFICATION_BROWSER_SLOTS` | drive issuers' search forms in a browser; browsers at once per process | off / 4 |
| `VERIFICATION_MAILBOX_CHECK` | read Oracle's share mail (`CERTVIEW_IMAP_*`) | off |
| `VERIFICATION_DISCOVERY` | the discovery agent for unknown issuers | off |
| `PORTAL_DEMO_ACCOUNTS` | the published demo desks: `1` for all, `students` for the student ones | off |
| `PORTAL_ALLOWED_HOSTS` / `PORTAL_FORWARDED_HEADER` | public host names (a tunnel's); the client-address header it sets | none |
| `PORTAL_SECRET_KEY` | the key for seals and login counters (hex, 32 bytes or more) | written once to `outputs/secrets/` |
| `PORTAL_SESSION_IDLE_MINUTES` / `PORTAL_SESSION_MAX_HOURS` | session lifetime | 60 / 12 |
| `PORTAL_RATE_LIMIT` / `PORTAL_RATE_LIMIT_SCALE` | per-device limits; scale for a room behind one address | on / 1 |
| `PORTAL_HOD_CAPACITY` | open forms per Head of Department | no limit |
| `PORTAL_OPEN_SIGN_IN` | the developer door, for tests only; `serve.py` refuses to start with it | off |
| `PORTAL_API_DOCS` / `PORTAL_CORS_ORIGINS` | serve `/docs`; extra browser origins | off / none |

</details>

<details>
<summary><b>Sign-in, accounts and demo desks</b></summary>

One form for everybody: a University registration number (8 digits for a student, shorter for staff, such as 30648) and a password chosen for this portal. Nobody picks a desk; a login ID belongs to exactly one account.

- **Students create their own account.** Staff numbers are shorter, so no student can claim one before the Internal Team adds its holder.
- **Every other desk is added by the Internal Team** under People and access, which shows a one-time setup code once. Nobody can make themselves a Head of Department.
- **A forgotten password:** the Internal Team resets the account and issues a new setup code.
- **Passwords** are 8 to 128 characters, not the login ID, not a common password, and stored only as a salted scrypt hash (N=2^15, r=8, p=3). Five wrong tries from one device lock that device out of that ID for 15 minutes; thirty from anywhere lock the ID until a reset. One account holds one live session.

Demo desks exist only with `PORTAL_DEMO_ACCOUNTS` set, are tagged "demo account" wherever they appear, and prove nothing about who acted. The first person to use a code chooses the password.

| Demo desk | Login ID | Setup code |
|---|---|---|
| Student | `12416912` | `EDU-DEMO-0417` |
| Committee: Head of Department / Faculty Member | `hod.cse` / `faculty.cse` | `EDU-DEMO-HOD1` / `EDU-DEMO-FAC1` |
| Committee: a second Head of Department, for routing | `hod.eee` | `EDU-DEMO-HOD2` |
| Head of School / Coordinator of School | `head.school` / `coord.school` | `EDU-DEMO-HOS2` / `EDU-DEMO-COS1` |
| Category Incharge, one per category | `incharge.nptel`, `incharge.grade`, `incharge.attendance`, … | `EDU-INCH-NPTL`, `EDU-INCH-GRAD`, `EDU-INCH-ATTN`, … |
| Internal Team | `team.admin` | `EDU-DEMO-TEAM` |

</details>

<details>
<summary><b>Routing, holds, notes and analytics</b></summary>

**Routing.** A sent nomination goes first to the student's own Head of Department, who keeps it or passes it on with **Send to**, a list of the Heads who cover its subject. A student with no Head allocated is routed by `src/routing/`: an admit card or score card to the whole Committee, anything else by subject domain. Each Head keeps domains, courses taught and benefit sentences under **My routing profile**.

**Holds.** A Head of Department can put an incomplete nomination on hold with what to add and a deadline. It stays on their desk, the student is told, and it comes back to the same Head when sent. After the deadline the student can no longer send it, and the Head decides.

**Notes.** **Write it properly** turns a reviewer's few words into the message the student reads; the reviewer checks it before confirming. The Category Incharge sees who passed a nomination on and their designation.

**Analytics.** A Head of Department's tab counts their own department and never puts a student's name beside an outcome. The Head of School and the Coordinator of School see every department and every reviewer's workload. To see the charts full, seed fictional nominations into a **copy** of the database, never the live one: `python scripts/seed_demo_analytics.py --db copy.sqlite` (`--clear` removes them).

</details>

<details>
<summary><b>Security</b></summary>

Full threat model and measurements: [`docs/security.md`](docs/security.md) and design rules §5.

- **Uploads** are identified by magic bytes, never the extension. A PDF's streams are unpacked once under a ceiling before any reader opens it, because 10 MB of zeros is 10 GB unpacked.
- **PDFium runs in a process of its own** under a clock and a memory limit, one file at a time (`src/extraction/pdfium_guard.py`).
- **Prompt injection:** extraction output is schema-constrained, and a document with text addressed to its reader has every value held for confirmation (`tests/test_extraction.py::TestPromptInjection`).
- **Sealed drafts:** everything the server prepares for the browser to carry back is sealed with an HMAC bound to the student, so a payload edited in developer tools is refused (`src/api/integrity.py`, `tests/test_hardening.py`).
- **Access:** authorisation is on the routes, and another desk's nomination answers 404, not 403. A reviewer's queue rows carry no student email, phone or photo.
- **SQL:** every statement is built from reviewed constants with bound values; `tests/test_sql_injection.py` walks the source tree to keep it that way.
- **Rate limits** per device, a host-name check, security headers, and a security log the Internal Team can read.

</details>

<details>
<summary><b>Data handling</b></summary>

- `data/`, `outputs/` and every document format are gitignored. No institutional data, sample document or extracted PII belongs in this repository.
- An uploaded page is held only while a decision is outstanding. Accepting or rejecting a nomination purges its evidence; what the system learned from it (document layout features, verification methods, category precedent) is kept.
- No document and no note is sent to a hosted AI service. The issuer check sends a certificate ID to that issuer's own site, and nowhere else.

</details>

<details>
<summary><b>Command-line demos, training and tests</b></summary>

```bash
python demo_eligibility.py              # Stage B: three worked scenarios, full text report
python demo_extraction.py [data/raw]    # Stage A: routing and cost, synthetic or your own documents
python demo_suggest.py                  # category suggestion: rule, TF-IDF and encoder compared
python demo_verification.py             # issuer provenance on five documents, offline
python demo_mapping.py                  # Stage C: the three baselines
python demo_agent.py [--benchmark]      # Stage E: one traced run, or every planner compared

python scripts/train_doctype.py [--quick] [--no-embedding]   # Stage A1
python scripts/train_retriever.py [--no-finetune] [--rerank] # Stage C
python scripts/benchmark_planners.py [--deterministic-only]  # Stage E
python scripts/benchmark_assistant.py   # the analytics assistant: model against keyword rules
python scripts/load_test.py             # how many people one server takes

pytest                                  # 2,770 passed, 1 skipped (about 5 minutes)
```

One training run writes the checkpoint to `outputs/checkpoints/`, its card to `docs/`, the metric tables to `outputs/reports/`, and a run record (git SHA, seed, device, library versions, config, metrics, baselines) to `outputs/runs/`. `DOCTYPE_MODEL=off` pins Stage A back to the phrase table, which is how the difference is shown rather than described. CI runs ruff, the suite on Python 3.11 and 3.13, and a real `--quick` training run on CPU.

```python
from src.eligibility.engine import evaluate_all
from src.eligibility.report import render_summary
from src.schemas import Achievement, Category, StudentProfile

profile = StudentProfile(
    student_id="anon-0001",          # pseudonymous: never a registration number
    cgpa=8.42,
    attendance_excluding_bonus=88.0,
    attendance_excluding_bonus_and_duty_leave=84.0,
    year_of_study=3,
)
achievement = Achievement(category=Category.NPTEL_MOOC, seeks_full_course_equivalence=True)
print(render_summary(evaluate_all(profile, achievement)))
```

`evaluate_all` runs every documented category, not only the one claimed, so a student sees benefits they did not think to ask about.

</details>

<details>
<summary><b>Eligibility states and the Manual's contradictions</b></summary>

| Status | Meaning |
|---|---|
| `ELIGIBLE` | every gating criterion is satisfied |
| `NOT_YET_ELIGIBLE` | at least one criterion is unmet, with the gap quantified |
| `INDETERMINATE` | nothing is unmet, but an input is missing |
| `CRITERIA_PENDING` | the category publishes no criteria to check against |

`INDETERMINATE` exists so a missing input never becomes a rejection, and `UNMET` outranks `UNKNOWN` so a real gap is never hidden behind a missing one.

The engine reports these instead of resolving them by assumption (`docs/data_gaps.md`):

- **Revenue Generation attendance relaxation:** two tables in the guide give different thresholds.
- **Overlapping revenue slabs:** ₹10,000 falls in two published slabs, and any amount from ₹50,000 in two more. Whether they add up is not stated; all matching slabs are reported.
- **Category count:** the University's EDU Revolution site lists 13 categories, the guide's text says 11 and details 10. The three undocumented ones return `CRITERIA_PENDING`; no criteria are invented for them.

Every checklist entry carries its provenance: `PUBLISHED` (named in the guide), `DERIVED` (follows from a published criterion, and must name it) or `PROVISIONAL` (a reasonable expectation, flagged, never shown to a student as firm).

</details>

<details>
<summary><b>Repository layout</b></summary>

```
config.py                  every path, seed and hyperparameter
src/
  eligibility/             published thresholds, one rule per category, the send gate
  documents/               per-category checklists, each entry with provenance
  extraction/              upload checks, PDF limits, PDFium helper, OCR, QR, AI-tool labels, the reading cascade
  models/doctype/          Stage A1: dataset generator, baseline, classifiers, evaluation
  research/                Stage A3: MOOC list, researched catalogue, local lookup
  verification/            the issuer registry, the four check routes, Verify, browser capture
  discovery/               the LangGraph agent that finds how to check a new issuer
  mapping/                 Stage C: corpus, retrievers, fine-tune, rerank, evaluation gates
  suggest/                 which category an uploaded document belongs under
  committee/               review list, name matching, note drafting with the local model
  workflow/                accounts, transitions, the store, seals, the security log, decision sheets
  routing/                 Head of Department profiles and assignment
  analytics/               metrics, reports, the assistant for the oversight desks
  learning/                what is kept from decisions after the files are purged
  admin/                   the benefit catalogue, audited per field
  agent/                   Stage E tool loop (demo and benchmark)
  api/                     FastAPI routes: portal, admin, routing, analytics, hardening
  hardware.py              picks the local model tier from GPU memory
frontend/                  Vite + React + TypeScript portal
scripts/                   serve, access codes, training, benchmarks, load test, TLS
tests/                     2,771 tests
docs/                      design rules, criteria, data gaps, security, model cards
outputs/runs/, reports/    one record per experiment, and the rendered metric tables
```

</details>

## 👥 Author

Ishaan Sandhwar, Reg. 12416912, B.Tech CSE (AI & ML), Lovely Professional University.
Built for EDU Revolution, Division of Academic Affairs. The criteria come from the EDU Revolution Manual; where it is silent, the gap is listed in [`docs/data_gaps.md`](docs/data_gaps.md) rather than filled in.
