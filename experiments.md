# Experiments log

What was tried, what the numbers were, what it changed. Newest first.

---

## 2026-10-08 - a general reader for what a page is for, and a drafter that may not invent

**Goal:** a datathon certificate was read as a holder's name and a certificate number
and nothing else, so no title or description could be drafted from it - and any issuer
whose wording the rules did not know would have gone the same way. Build one reader for
every document rather than one more pattern (`src/extraction/model_read.py`).

**Setup:** the eight real documents on the author's machine (`data/raw`, gitignored): two
Oracle certifications (a text-layer PDF and a photo), two Infosys Springboard
certificates (text layer and photo), a datathon certificate (text layer), an Adobe
hackathon participation certificate (scan), a CodeXtreme top-30 certificate (photo) and
an LPU Certificate of Merit (a scan under a heavy watermark). Local Qwen2.5-3B-Instruct,
4-bit on the RTX 3050, greedy. A throwaway cache; nothing served to the portal.

**Baseline:** the rules alone - the registry layouts and the generic patterns.

**Result:**

| Fact | Rules alone | Rules + model reader | + the three reading fixes below |
|---|---|---|---|
| What the page is for | 5 of 8 | 7 of 8 | 8 of 8 |
| Who issued it | 4 of 8 (2 of them LPU, by the last-resort pattern) | 7 of 8 | 7 of 8 |
| Its date | 4 of 8 | 8 of 8 | 8 of 8 |

No value kept on the final run was wrong, checked by hand against each page. About 2-3
seconds a page on the 3050. The issuer still missing is Infosys Springboard's DBMS
certificate, which prints no issuer's name at all; the portal fills it from the
certificate's signed QR code.

How it got there, run by run:

1. First prompt. For the datathon the model answered the heading, "Certificate of
   Achievement" - dropped by the heading check. For CodeXtreme it answered the
   student's programme, "B.Tech.CSE/IT" - kept, wrongly. For the LPU certificate,
   nothing: its first 3,000 characters were watermark.
2. Three invented examples in the prompt; a programme or department is never what a
   page is for; runs compared with the spaces taken out as well (OCR had printed
   "Top30PositioninCodextreme4.0-Java"); and lines printed three times or more removed
   before the page is shown. The datathon and CodeXtreme then read right. The Adobe
   page's issuer came back as "Adobe University Hackathon" - the event, not its
   organiser.
3. An issuer may not repeat what the page is for, and the prompt says so. Third column
   of the table.
4. The two left short, looked at rather than reported:
   - **The LPU Certificate of Merit** prints its course in bold across a faint "LOVELY
     PROFESSIONAL UNIVERSITY" watermark, and OCR read the watermark instead: 111 lines,
     no course. With every pixel lighter than 200 lifted to white first, the same page
     read as 41 clean lines with the course, in 3.5 s instead of 8.7 s (the same at 160
     and 180). The second pass runs only on a page that reads like a watermark - lines
     printed three or more times making up a quarter of the read - because lifting
     light ink everywhere would also lift light text a page means. The rules then read
     "named" as the course, out of "skill development course named"; the connector
     words now lead to the title on the next line and are never a title alone.
   - **The Adobe certificate** read "Participation in Adobe": the rules stop at a line
     end, and the title went on to "University Hackathon organised by Adobe." A title
     that began part-way along a line and stopped where the line did is now asked for
     whole, and the longer answer is kept only if it holds the rules' title and is
     printed. The model had answered nothing for a participation certificate until
     the prompt carried an invented example of one.

   Last column of the table.

**The claim drafter, on the same eight.** On the first run all six drafts the local
model wrote used words no document gave: "Graduate Certificate in Data Science" for the
datathon (whose facts then named only an issuer and a date), "an upgrade to" and "this
grade upgrade certificate" out of the category's name, "Adobe training" for a
hackathon, "upgrading their programming skills" for a C++ course, "achieving the role
of" for an Oracle certification. On a later run two more drafts were true and left the
achievement out ("Awarded by Oracle on May 27, 2026."). Now the prompt carries no
category; every word of a draft must be in the facts or in a fixed list of
sentence-building words; and a description must name what was achieved. On the final
run the model's draft was kept for one document - "TransOrg Analytics awarded this
certificate on 24 Sep 2026 for Best Pipeline Position in the AgentIQ DATATHON." - and
the template stood for the other seven, each of them true to its page.

**Conclusion:** switched on (`DOCUMENT_MODEL_READ`). Eight documents prove eight layouts,
not every layout; what carries to the next issuer is the mechanism - a value is kept
only where the page prints it. Once the drafter's model route may not invent, it adds
little over the template; it stays because a fluent sentence that is true still reads
better, at two seconds a draft.

---

## 2026-09-17 (evening) - three requested modules, and one address pattern that was wrong

**Asked for:** an offline QR signature verifier (Ed25519 or RSA), a Simplilearn recipe at
`https://certificates.simplilearn.com/[CERT_ID]` with a dummy-id check first, and a
synthetic 5-topic syllabus from the local model for course mapping.

**The Simplilearn address was probed before anything was built.**

| Address | What it answered |
|---|---|
| `certificates.simplilearn.com/DUMMY_TEST_99999` | 403 AccessDenied from Amazon S3 behind CloudFront - a bucket; a missing key and a wrong pattern look identical |
| `verify.simplilearn.com` | 200, "Master Program, PGP certificates issued after July 15th 2020"; the directory is an Accredible frame calling `api.accredible.com` |
| `www.credential.net/DUMMY_TEST_99999` and `/48213317` | 200 with the same 26,317-byte page for both - a JavaScript shell |
| Same, rendered | "Oops! We can't seem to find what you're looking for." - still rendered with every request off `credential.net`/`accredible.com` blocked |

A recipe on the requested address would have reported every genuine certificate as not
found. It was built on the rendered Accredible page instead: the fixed dummy and a
shape-matched control first (each must render the not-found message and never the
name), then the real id, confirmed only when the page names the holder and Simplilearn.
**Live run with a placeholder id and name: 9.6 s, both controls clean, placeholder
NOT_FOUND.** Not yet proven: that the id printed on a Simplilearn certificate is the
Accredible id - so NOT_FOUND maps to an answer for a person, never to "no record".

**QR verifier.** `signed_qr` gained RsaSignature2018 (JWS `PS256`, RSASSA-PSS SHA-256)
beside Ed25519Signature2018, and keys as PEM or base58; `qr_verifier.verify_certificate_qr`
is the async file-level entry point returning `verified / signed_name / name_match /
reason`. The Ed25519 path still checks the issuer's own sample (live script rerun). The
RSA path is proven only against its own signer. A test fails if any non-loopback
connection or DNS lookup is attempted; Windows' asyncio connects a loopback pair to wake
its own loop, which a first version of that guard mistook for a network call.

**Synthetic syllabus.** Query expansion on the certificate side only (HyDE-style), local
Qwen2.5-3B, greedy, cached per title, off unless `MAPPING_QUERY_EXPANSION` is set. Live,
"Deep Learning Specialization" in 29.3 s including the model load: Introduction to Neural
Networks; Convolutional Neural Networks (CNNs); Recurrent Neural Networks (RNNs) and
Long Short Term Memory (LSTM); Advanced Optimization Techniques in Deep Learning; Transfer
Learning and Its Applications. **No retrieval figure is claimed:** the only mapping labels
in the repository are synthetic, so title-only against expanded cannot yet be scored.

**Tests:** 44 new, 1,255 total; ruff clean.

## 2026-09-17 (later) - a discovery agent, and the attack the one-prompt version falls to

**Goal:** verify issuers the registry has never seen. Prompted by a batch coordinator's
claim that the project could be rebuilt "in one prompt with 100% verification", and by a
Gemini-written spec for a LangGraph agent: search for the portal, read the DOM, have
GPT-4o write a recipe, test it with the certificate under review, save it when the name
appears.

**The flaw in that spec, demonstrated.** A portal that repeats its input - "No record
found for Asha Verma" - carries the holder's name for a certificate that does not exist.
`test_a_portal_that_echoes_the_name_never_becomes_a_candidate` builds that portal and a
forged identifier:

| Check | Forged identifier on an echoing portal |
|---|---|
| The spec's test: name appears after running the recipe | **passes** - and the recipe would be saved for every later certificate |
| This agent: control identifier first | name appears for an identifier that cannot exist → recipe refused; the forged identifier is never sent |

**What was built** (`src/discovery/`, LangGraph `StateGraph`): entry routes a QR address
straight to `inspect_dom` and searches only without one (Ishaan's rule); addresses are
screened before any fetch (https only, no private, loopback, link-local or credentialed
hosts, DNS answers checked); the browser aborts every request off the portal's domain;
the DOM is stripped of scripts and hidden values before a model sees it and
instruction-shaped text is flagged; the recipe schema is closed and refuses any address
off the portal's domain whatever the model says; the model is `providers.py`'s, with a
rule-based form reader when none answers; the sandbox runs a shape-preserving control
identifier first; what passes is a **candidate** until the Internal Team approves it with
an explicit confirmation; only approved recipes are used at upload; no name, identifier
or page text is stored.

**Live, through the running server:** a QR address to example.com was read by the real
async browser inside uvicorn, the model answered that the page has no lookup, and the run
ended at "needs a person" in about 12 s. A QR address to `https://127.0.0.1:8000/…` was
refused before anything opened. The model's honest "no form here" was first reported as a
schema failure; fixed the same hour, with a test.

**Not yet proven:** a real unknown issuer end to end (search needs `TAVILY_API_KEY`, not
set on this laptop), and a recipe driven on a real portal with a real credential.

**Tests:** 38 new; ruff and tsc clean.

## 2026-09-17 - a signature checked offline, proven on the issuer's own sample

**Goal:** automatic verification for Infosys Springboard certificates, raised by Ishaan
for Recognition of Prior Learning. Its QR code opens nothing in a phone scanner; only
verify.onwingspan.com reads it.

**What the code turned out to be.** The verify page is an Angular build of Sunbird RC
(the stack behind DIVOC and CoWIN certificates). Its public bundle showed the QR holds a
ZIP containing `certificate.json`, a W3C Verifiable Credential signed with
Ed25519Signature2018, checked in the browser against one published Ed25519 key
(`DaipNW4x…`). There is no revocation call and no lookup: the check is the signature.
The bundle also ships a signed sample credential - a test vector from the issuer's own
signer.

**Method.** Canonicalise the proof options (under the credential's `@context`) and the
credential with URDNA2015 (pyld 3.3.0), SHA-256 each, and check the detached JWS
(`EdDSA`, `b64: false`) over `header + "." + sha256(proof) + sha256(document)` with
`cryptography`'s Ed25519.

| Input | Result |
|---|---|
| Issuer's signed sample, as shipped | **checks** |
| Same sample, `endDate` moved one year | does not check |
| Same sample, `issuanceDate` changed (live script) | does not check |
| Key in the page today vs key pinned | identical |

The first run matched byte for byte, so no canonicalisation variants had to be tried.
Reproducible with `python scripts/check_signed_qr_vector.py`, which downloads the page,
lifts the key and the sample, and never prints the sample's demonstration name.

**What it found that a first reading would have missed.** JSON-LD drops any term its
context does not define before canonicalising, so a field added to a signed credential
leaves the signature intact. A test proves it: `studentName` added after signing, and
the signature still checks. The holder name is therefore read only when it appears as a
literal in the canonical form the signature covers.

**Two design choices, and why.** The issuer is identified by the key a signature checks
against, not by the organisation name - the issuer registry matches names by containment,
so registering "Infosys Springboard" there would have sent every Infosys internship offer
letter to a QR scanner. And the JSON-LD contexts are vendored, never fetched: a fetched
context lets a document decide what its own words mean.

**What is still unproven:** a real Springboard certificate end to end - that its code
survives rendering from the PDF at `RENDER_SCALE` 3.0 and that the name field Infosys
writes is one the reader looks for. The sample uses `issuedTo`. Asked for one.

**Tests:** 21 new, 1,173 total; ruff clean.

## 2026-09-02 (later still) - worked examples, and a measurement that was simply wrong

**Goal:** the Category Incharge demonstration ends on `Download decisions`, and that
workbook lists only *settled* nominations. On a database where nothing has been
decided it opens to a header row and nothing else, which is a worse answer than not
opening it. Ishaan asked for examples in Grade Upgradation, and for more to show on
the Internal Team's catalogue screen.

### The measurement that was wrong, and why it matters

The first reading of the demo database reported `benefits 0` and was repeated back as
"the catalogue is empty, press Seed". It held **22 rows**, written at 03:53 that
morning.

The database runs in WAL mode. `nominations.sqlite` had not been written since
1 September; everything after that sat in a 589 KB `nominations.sqlite-wal`. A bare
`sqlite3.connect()` opened against the main file did not recover that journal and
reported the main file's contents, which were stale by a day. Reading through
`Store()` - which opens read-write and recovers on open - returns 22.

**Inspect this database through `Store().connection()`, never a bare
`sqlite3.connect()`.** The bare connection does not error; it returns a confident,
stale answer, which is the failure mode that actually costs something. The
`nominations 0` half of that same reading was correct, which is what made the wrong
half credible.

### Grade Upgradation catalogue: one entry to nine

The seed collapsed the whole 22-row matrix into a single card reading "A 22-row matrix
over patents, Scopus-indexed publications, copyright and design registrations, and
Tier-I hackathon placings". Accurate, and useless to a student deciding whether they
have a claim.

`_grade_upgradation_entries()` now derives one entry per achievement route from
`GRADE_UPGRADATION_MATRIX`, the same way `_revenue_entries()` derives from
`REVENUE_SLABS`. Derived rather than retyped, so the catalogue cannot offer a route
the rule engine does not honour and cannot drift behind it.

Nine entries, not twenty-two: the matrix has 22 rows over 9 routes, and one card per
row would print "1 grade upgradation, up to A" seven times while burying the
distinction that matters, which is what the student actually did. The levels within a
route stay visible one line each in `description`.

`seed_published` is idempotent **per category**, so the old single row had to be
deleted before the nine would land. Catalogue total 22 → 30.

### Five settled examples

`scripts/seed_demo_nominations.py` writes five Grade Upgradation nominations and
carries each through `SUBMIT → COMMITTEE approve → INCHARGE decide` - the real route,
through `Store.apply`, so `next_stage` checks every move and the workbook's
"decided by" and "reached incharge on" columns are filled by the same code path a
person would have driven. Three accepted, two rejected.

Both rejections quote a published rule rather than paraphrasing it. One is the
hackathon-participation rule, which criteria.md §8 states in as many words, and it is
in the set deliberately: a queue holding only acceptances demonstrates half a system.

**No evidence is attached, and the honest reason is not the obvious one.** A settled
nomination has its evidence purged the moment it settles (design rules §5, in
`Store.apply`), so anything attached would be deleted on the way to ACCEPTED and the
fixture would be pretending to hold documents it does not.

Idempotent by a `demo_seed` marker in the payload; `--clear` removes them.

Verified end to end: `decision_rows` returns 5, `to_xlsx` produces 6,099 bytes as
`edurev-decisions-grade-upgradation.xlsx`, department Examination, and the section
sign in the rejection reasons survives the round trip.

920 tests, all passing.

---

## 2026-09-02 (later) - the packet meter was asked about, and it had a real bug under it

**Goal:** Ishaan asked whether multiple files can be uploaded for Revenue Generation -
bank statement, ITR, business licence together. They can: `Evidence.tsx:133` carries
`multiple`, `take()` loops the whole `FileList`, and `evidence` is keyed on
`(nomination_id, document_id)`. The question was worth chasing anyway, because the
files upload and the meter does not move.

### The measurement

Requirements per category, against what `DOCUMENT_TYPE_TO_CHECKLIST_CODES` can
actually satisfy:

| Category | Typed by classifier | Nomination form | From the record | Needs a tick | Total |
|---|---|---|---|---|---|
| Duty Leave | 3 | 0 | 0 | 4 | 7 |
| Community Service | 3 | 1 | 0 | 1 | 5 |
| Revenue Generation | 2 | 1 | 0 | **4** | 7 |
| Internship Beyond Curriculum | 3 | 1 | 0 | 2 | 6 |
| NPTEL / MOOC | 2 | 1 | 0 | 1 | 4 |
| Projects | 2 | 1 | 0 | 2 | 5 |
| Grade Upgradation | 3 | 1 | 1 | **0** | 5 |
| Recognition of Prior Learning | 0 | 1 | **3** | 2 | 6 |
| Semester Abroad | 0 | 1 | 0 | 3 | 4 |
| 10% Attendance Benefit | 0 | 1 | 0 | 1 | 2 |

### The bug, and it is a real one

`DocumentType.PUBLICATION` and `DocumentType.PATENT` are **trained labels** - they sit
in `src/models/doctype/dataset.py` with their own phrase sets, including "CERTIFICATE
OF GRANT OF PATENT" and "THE PATENT OFFICE, GOVERNMENT OF INDIA". The classifier types
them correctly. Neither appeared in `DOCUMENT_TYPE_TO_CHECKLIST_CODES`.

So a student uploading a granted patent had it read, typed, and then satisfy nothing:
Grade Upgradation went on asking for patent proof while holding the patent. That
category is the one built on exactly these two documents - a granted patent or a Q1
paper is the top of its ladder - so the miss landed where it cost most.

Two entries added. **Grade Upgradation goes from 1 of 5 requirements reachable to 3 of
5, 20% to 60%.**

**Why the existing tests did not catch it.** `test_the_map_covers_every_type_the_endpoint_can_return`
and `test_every_mapped_code_is_a_real_checklist_entry` both check the map *forwards* -
everything in it points at something real. Nothing checked *backwards*, that everything
the classifier can emit is in the map. That is now
`test_every_type_the_classifier_can_emit_has_a_mapping`, with UNRECOGNISED as the one
exemption, because mapping to nothing is what UNRECOGNISED means.

### Three different problems wearing one progress bar

The remaining gap is not one thing, and the checkbox fix on its own would paper over
the third of them:

1. **A document the classifier can type.** Meter moves by itself. Working.
2. **A document it cannot type but the student has** - business registration, client
   invoices, travel proof, work descriptions, and `NOMINATION_FORM`, which appears in
   **nine of the ten** checklists. There is no training data for these and inventing
   some would be worse than the gap. A student tick is the honest answer, shown as a
   *different state* from a document the system read - what the student asserts and
   what the system verified are not the same claim, and a reviewer must be able to see
   which is which.
3. **Not a document at all.** `CGPA_RECORD`, `PREREQUISITE_SUBJECT_MARKS`,
   `RPL_EXAM_RESULT`, `MAPPED_COURSE_GRADE` live in the academic record. Three of them
   are why Recognition of Prior Learning reads 0 of 6 - that category's own strength is
   that the CPE route needs no upload, and the checklist renders that strength as
   failure. `CGPA_RECORD` is the sharpest case: **the student already typed their CGPA
   into the form**, so the system holds the answer and asks for it anyway.

A single percentage over all three kinds cannot be honest. Requirements need a *kind*,
and only the first two belong in an upload meter at all. Grade Upgradation, after this
fix, is 3 typed + 1 form + 1 record + **0 needing a tick** - it can reach 100% with no
student assertion whatsoever, which is not true of any other category.

**Loose end noticed, not touched:** Semester Abroad still carries a four-item checklist
although its rules were withdrawn from the engine on 26 August as belonging to no
supplied document. One or the other is wrong.

---

## 2026-09-02 - the decode was not the floor after all

**Goal:** the 2026-09-01 entry closed by calling the remaining 6-33 seconds "the
price of running a 3B locally". That framing assumed the decode rate was a
property of the card. It is a property of the card *and of plain greedy decoding*,
and only the first of those is fixed.

**What changed:** prompt-lookup decoding - `prompt_lookup_num_tokens=10` on the
`generate` call in `local_polish.py`. Before each step the generator takes the
last few tokens, finds the same run earlier in the sequence, and proposes what
followed it; the model verifies the whole proposal in one forward pass and keeps
the prefix that matches its own argmax.

### Measured, serialised, nothing else on the GPU

| | tokens | greedy | lookup=10 | | 
|---|---|---|---|---|
| Short note (113 chars) | 91 | 7.7s, 11.8 tok/s | 6.5s, 14.1 tok/s | 1.20x |
| Long note (895 chars) | 304 | **25.0s, 12.2 tok/s** | **19.4s, 15.7 tok/s** | **1.29x** |

Widths 5, 10 and 15 all landed within 0.2s of each other on the long note
(20.0s / 19.4s / 19.6s), so 10 is the middle of a flat region rather than a tuned
value. The greedy column reproduces yesterday's 10.8-12.7 tok/s, which is what
makes the comparison worth reading at all.

**The output is identical, not comparable.** Under greedy decoding a proposed
token survives only where it equals the argmax, so the result is exactly what
plain greedy would have produced. `scripts/benchmark_polish.py` asserts this per
arm rather than assuming it, and every arm reported `same output`. There is no
quality trade to weigh, which is the whole reason this lever is worth pulling and
a smaller model was not.

**Why 1.29x and not the 2-3x this technique gets on summarisation.** The note is
*translated* from Hinglish, not copied, so most of the `english` field is genuinely
new text with no earlier n-gram to find. What does hit is the part that must be
verbatim - amounts, dates, the URL, the identifier, held by rule 3 of the prompt -
and the `claims` array, which rule 9 requires to restate the English text. Roughly
a third of the output is recoverable, and roughly a third is what came back.

**Why a miss costs almost nothing here.** This is the 1.5B result read from the
other side. That experiment showed decode on this card is bound by per-layer
dequantisation rather than arithmetic - which is why *halving* the parameter count
halved the throughput instead of doubling it. The same fact means a forward pass
over ten proposed tokens costs close to what one costs, so a rejected proposal is
nearly free.

### Where that leaves the feature

With `POLISH_WARM=1` moving the ~20s load into server startup, a long note now
costs **about 19 seconds** end to end rather than a load plus 33. The remaining
decode is real and is still the price of keeping a student's own words on this
machine - but "the decode is the floor" was too strong a claim to have made from
one decoding strategy.

`POLISH_MODEL`, `POLISH_LOCAL` and `POLISH_WARM` were documented in `.env.example`
in the same change. All three were readable only from source before, and
`POLISH_WARM` is the one that matters before a demonstration.

---

## 2026-09-01 (later) - the note rewriter is slow, and the small model is worse

**Goal:** a student reported the note rewrite taking a long time. It runs
synchronously on `POST /api/note/polish` behind a local Qwen2.5-3B in 4-bit on a
4 GB RTX 3050, so the question was where the seconds actually go.

### Two costs, and only one of them is the decode

| | 3B 4-bit | 1.5B 4-bit | 1.5B fp16 |
|---|---|---|---|
| Load, once | 20.0s | 7.1s | 9.2s |
| Short note (117 chars) | 82 tok, 6.4s, **12.7 tok/s** | 72 tok, 10.9s, 6.6 tok/s | 85 tok, 52.7s, 1.6 tok/s |
| Long note (837 chars) | 360 tok, 33.4s, **10.8 tok/s** | 240 tok, 43.3s, 5.5 tok/s | 299 tok, 164.0s, 1.8 tok/s |
| Fact-survival guard | passes both | **fails the long note** | **fails the long note** |

Warm-up generation discarded before timing, nothing else on the card, same note
and same greedy decode throughout.

**The smaller model is the wrong trade twice over.** Qwen2.5-1.5B in 4-bit is
roughly half the throughput of the 3B rather than double it - a 1.5B does not
saturate the card, so per-layer dequantisation overhead dominates and the smaller
weight count buys nothing. In fp16 it is worse again: at ~3.1 GB of weights plus
the KV cache it does not fit a 4 GB card cleanly and the decode falls to under
2 tok/s, which is the signature of spilling off the device.

And it is not only slower. On the long note the 1.5B **dropped the URL and the
numbers 12, 28 and 30**; in fp16 it dropped 28. Those are exactly the failures
`survives()` exists to catch, so the guard discarded the rewrite and the student
would have got their own text back - correct behaviour, and a rewrite that never
appears is worse than a slow one. **The default stays at 3B.**

### The change that did not do what it was meant to

The first fix was a length-aware token budget (`_BUDGET_MULTIPLE`) and a stopping
criterion that halts once the JSON object closes. Measured against a flat 1200,
both configurations produced **identical token counts** - 82 and 82, 360 and 360.
The model already emits its stop token right after the object on well-formed
output, so neither change saves anything in the normal case.

They are kept, because what they actually bound is the tail: a small model that
opens with a sentence, or keeps writing after the object, previously ran to 1200
tokens - about two minutes at the measured rate. That is now impossible. But the
honest framing is *a bound on the worst case*, not a speed-up, and the first draft
of this entry claimed a 6.4x improvement from a benchmark that had the test suite
running on the same GPU. Re-run serialised, that number disappeared.

### What actually helps

`POLISH_WARM=1` loads the weights during FastAPI's lifespan instead of on first
use, moving the measured 20 seconds off whoever writes the first note. Off by
default - most sessions never write one, and 2 GB of VRAM for a request that may
never come is the reason the loader was lazy to begin with. On for demonstrations.

The remaining 6-33 seconds is decode, and on this card it is the price of running
a 3B locally rather than sending a student's own words to a company. That is a
design rules §6 trade that was made deliberately and still holds.

---

## 2026-09-01 - the approval chain had one desk too many

**What changed, and why it is not a refactor.** The supervising faculty corrected
the process this system models: there is no separate Head of School approval desk.
Heads of School and of Department sit **on** the Standing Committee - which
`docs/criteria.md` §1 already recorded as "constituted by the Head of School", and
which nobody had read as membership rather than sequence. The desk after the
Committee is the **Category Incharge**, and there is one per nomination category:
the person holding Revenue Generation is not the person holding Grade Upgradation.

The old chain was Student -> Committee -> Head of School -> (Category Incharge,
drawn on the sign-in rail as a terminus with no account). The corrected chain is
Student -> Committee -> Category Incharge, and that last desk now has a seat.

**Course mapping is a separate fact and did not change.** The Head of School still
decides which course a benefit maps onto (design rules §2). They simply exercise
that from the Committee rather than from a desk of their own, so the mapping panel
moved from the second reviewer to both reviewers.

### What the correction cost

125 references across 31 files. The mechanical part - `Role.HOD` to
`Role.INCHARGE`, `Stage.HOD_REVIEW` to `Stage.INCHARGE_REVIEW` - was the small
half. The half that mattered was that a role gained **state**: an Incharge session
carries the category it holds, so `visible_to` and `can_see` took a third
parameter, and the store refuses a session that gets it wrong in either direction
(an Incharge without a category, anyone else with one).

Scoping is enforced in the query, not the screen, the same way the returned-work
rule already was. Two boundaries now hold instead of one: a returned nomination
never reaches an Incharge, and neither does another Incharge's category. Both are
404 rather than 403 - a 403 would confirm the nomination exists, which is not that
desk's to know.

**A migration, not a fresh database.** A demo database written yesterday holds
`"hod"` roles and `"hod_review"` stages, which are no longer members of either
enum, so the first read would have raised. `Store._migrate` rewrites them: the desk
did not change hands, and a nomination's category - fixed when it is created -
already says which Incharge now holds it. Old sessions are deleted rather than
rewritten, because there is no honest way to guess which category a Head of School
token had been holding.

### The desk that has somewhere to send the result

The Incharge is the last desk, so it is the first one with a downstream. The
Examination department updates a grade, the Attendance department applies an
attendance benefit, and neither reads this portal. `GET /api/decisions.xlsx` hands
the Incharge every settled nomination in the category they hold, as a workbook.

Three things it deliberately is not:

- **Not a decision.** Every row is an outcome already in the audit trail. A test
  asserts that building the sheet leaves every stage where it was (§2, rule 1).
- **Not a dossier.** It carries the decision, its author and the reason written -
  no document flag travels beside a named student (§2, rule 8).
- **Not the whole queue.** Returned work is excluded: it is back with the student
  and is not a decision anyone downstream can act on.

The acting-department column is filled for Grade Upgradation and the 10% Attendance
Benefit and left as "not published" everywhere else. The department follows from
the benefit granted rather than from the category, and the guide does not publish
that mapping - so it is a gap, recorded in `docs/data_gaps.md`, not a guess.

**Where the sheet found a bug:** the first version named the worksheet after the
category label, handling only Excel's 31-character cap. `NPTEL / Proctored MOOC`
contains a forward slash, which Excel refuses in a sheet name, and every export in
that category raised on save. Caught by the test that opened the workbook rather
than by the test that checked the response code - reading the artefact back is
worth more than asserting a 200.

**18 new tests, 917 total.**

---

## 2026-08-28 (later, 5) - the reranker learned the training set and nothing else

**Goal:** design rules §3 specifies Stage C as "bi-encoder retrieval, then
cross-encoder reranking". Only the first half existed. A cross-encoder reads
`[query] [SEP] [course]` as one sequence instead of comparing two vectors built
without either having seen the other, so it should separate the near-misses the
bi-encoder confuses.

### The first result was a bug, and checking saved it from the report

The first trained reranker scored held-out P@1 **0.133** against the bi-encoder's
0.600 - roughly what random ordering inside a 10-candidate window gives. That is a
publishable-looking negative result, and it was wrong.

Scoring six pairs by hand showed why: every score sat at 0.50 with a spread of
**0.005**. A `CrossEncoder` built on a bi-encoder checkpoint adds a randomly
initialised classification head, and 2 epochs at lr 2e-5 - correct settings for
fine-tuning a pretrained encoder - left that head at ~0 logits. It was not
reranking anything; it was returning a constant and the window order was
whatever `sorted` did with ties.

At 8 epochs and lr **1e-4** the head moves: positive-negative separation on
training pairs goes from +0.01 to **+0.57**. A fresh head needs a larger step than
the weights beneath it, which is obvious in hindsight and was not the first guess.

**Worth carrying into the report:** a metric alone could not tell those two states
apart. "The reranker does not help" and "the reranker is a constant function" both
look like a low P@1, and only inspecting the scores distinguishes them. Every
negative result in this project now gets that check before it is written down.

### The real result, and it is still negative

With the head actually training, held-out P@1 reached 0.200 - better than 0.133,
still far below the bi-encoder it reranks. The separation measured on both splits
says exactly what happened:

| queries | mean positive | mean negative | separation |
|---|---|---|---|
| trained on (90) | 0.869 | 0.211 | **+0.658** |
| held out (30) | 0.304 | 0.341 | **-0.037** |

It learned the training queries almost perfectly and transferred *nothing* - the
held-out separation is very slightly inverted, so on unseen queries it is a shade
worse than not reranking at all.

| retriever | P@1 | MRR | R@10 |
|---|---|---|---|
| fine-tuned bi-encoder | **0.600** | **0.755** | 1.000 |
| + cross-encoder rerank | 0.200 | 0.369 | 1.000 |

The bi-encoder generalises where the cross-encoder does not because it starts from
weights already trained for semantic similarity and learns through a contrastive
objective over in-batch negatives; the cross-encoder starts from a random head and
sees 720 pairs drawn from 90 distinct queries. Ninety queries is not a
cross-encoder's training set.

**Recall@10 is 1.000 in both rows, and that is the check that the pipeline is
right.** Reranking reorders a fixed candidate set, so recall at or below the
window depth is arithmetically unchanged. A reranker that appeared to improve deep
recall would be a bug, and `tests/test_rerank.py` asserts the invariance directly
rather than trusting the number.

**Decision.** design rules §3: report the negative result and recommend the
simpler method. `--rerank` is opt-in, off by default, and the bi-encoder alone
ships. The mechanism and its tests stay for the day there are enough real
achievement-course pairs to train on - the UMS mapping table would supply them.

---

## 2026-08-28 (later, 4) - the loop now refuses to finish work it has not done

**Goal:** the 3B planner completed every scenario by skipping `read_evidence` and
handing over a draft assembled without reading the student's documents. The loop
enforced legality - no invented tools, no out-of-order calls - but never
sufficiency.

### The rule

`stop_and_confirm` is refused while any tool is ready, applicable and unrun, and
the refusal names what is left. "Applicable" is the load-bearing word: a tool
carries an `applies` predicate, and `read_evidence` applies only when there are
uploads. Without that distinction the rule would refuse to finish a correct
Revenue Generation nomination that simply has no documents, which is most of them.

### What it did to the model planner

| planner | complete | correct | steps | before |
|---|---|---|---|---|
| deterministic | 100% | 100% | 7.3 | unchanged |
| Qwen2.5-3B | 0% | 0% | 10.7 | was 100% / 33% / 5.0 |

**Completion went from 100% to 0% and the behaviour improved.** The old 100% was a
draft handed over without the evidence in it. The metric that was right both times
is `correct`, which never exceeded 33%.

The prompt had to be corrected too, and that is worth recording rather than
quietly fixing: `PLANNER_SYSTEM` said "When the draft exists, choose
stop_and_confirm", which the new loop refuses. The model was obeying a stale
instruction. With the prompt describing the actual contract the 3B model reaches
every other tool - the per-scenario table shows only `stop_and_confirm` missing -
and then runs out of budget repeating steps.

**The refusal works as feedback.** From a traced run: step 7 chose
`stop_and_confirm` and was told `verify_evidence` was outstanding; step 8 it
called `verify_evidence`. It recovered from exactly the mistake the rule exists to
catch, then failed for the older reason - it repeated a tool, then returned an
unparseable reply, and two consecutive failures ended the run.

### A second bug the trace exposed

The same trace showed the draft reporting **"no documents checked against an
issuing authority"** on a packet that had just been verified. `_assemble_draft`
reads `state.verifications`, and the model had assembled the draft before
verifying. That is not an incomplete draft, it is a false statement in what the
student is shown.

Fixed with a general mechanism rather than a special case: a tool may declare
`summarises_run`, and such a tool becomes outstanding again once anything succeeds
after it. `assemble_draft` is the only one. That in turn required `ready_tools` to
offer a stale summariser again and the repeat-refusal to exempt it - without both,
the handover would block on a tool the loop would never offer, which is a deadlock
and is now a test.

The deterministic planner is unaffected in every case: it verifies before it
assembles, so its draft is never stale, and it still completes every scenario at
100% correctness.

---

## 2026-08-28 (later, 3) - the admin panel, and the bug that adding a role exposed

**Requested by the Division:** a panel where the internal team can add, update and
delete EDU Revolution benefits, with a tab for all categories. Until now a revised
slab meant editing `src/eligibility/constants.py` and redeploying, which puts the
Division's own catalogue behind a developer.

**Built:** `src/admin/` (records, audited CRUD, seeds), `src/api/admin.py` (six
routes, all requiring the new `Role.ADMIN`), and `frontend/src/portals/AdminPortal.tsx`.
Seeding fills nine categories with 22 benefits derived from the criteria this
project already transcribes - the revenue rows are read from `REVENUE_SLABS`
rather than retyped, so the catalogue cannot drift from the rule engine.

### Adding one enum member silently granted a queue

`Store.visible_to` matched STUDENT, then COMMITTEE, then **fell through to the
Head of School's query as its else branch**. Adding `Role.ADMIN` therefore gave
the internal team the Head of School's queue - including nominations under review
- without a line of code changing anywhere near the workflow.

`tests/test_admin.py::test_the_admin_takes_no_part_in_the_workflow` caught it on
the first run: 200 where it asserted 403.

Fixed at both layers, because either alone would have left the pattern intact:

* `visible_to` now matches every role explicitly and returns an empty list for
  anything else, with a warning. A visibility rule that widens by default is
  wrong however carefully the enum is maintained.
* The six nomination routes moved from `CurrentSession` - any signed-in role - to
  a new `WorkflowSession`, which admits only the three roles that take part in the
  workflow. So the route refuses before the query is ever reached.

**Worth keeping in the report.** The hard rules are enforced by tests rather than
by discipline, and this is the first time that machinery caught a live
authorisation defect rather than confirming a known one. It also argues for the
deny-by-default shape generally: the bug was not a wrong line, it was a right line
whose meaning changed when something was added elsewhere.

`test_api.py::test_every_write_route_is_on_this_system_s_own_resources` also
fired, as designed - five new write routes had to be added to the allowlist with a
justification each rather than appearing quietly.

### Two decisions that were not the obvious ones

**Delete retires.** There is no code path that drops a benefit row. A nomination
submitted last term was submitted against the catalogue as it stood then, and
hard-deleting would leave it pointing at nothing. The panel's Delete clears the
row from every listing, "Show retired" brings it back, and the confirm dialog says
that rather than implying a destruction that does not happen.

**Three categories seed nothing.** Social Media Presence, Co-curricular and Earn
Extra Credits have no published criteria at all, so their tabs come up empty
carrying that reason. A placeholder benefit would have been the invented rule
design rules §13 forbids, and it would have hidden a gap this project exists to
surface.

**Result:** 752 tests pass (29 new), ruff clean, frontend builds and lints clean.
Verified against a running server, not only the test client: seed writes 22 rows,
the category tab list returns all thirteen with their reasons, and a student
session gets 403 on every admin route.

---

## 2026-08-28 (later) - the 3B planner completed every run without reading the evidence

**Goal:** `planner.py` carries a `KNOWN_MODELS` list and a docstring saying
`scripts/benchmark_planners.py` scores every entry on the same scenarios. That
script did not exist, and the only planner result on record was a single 1.5B
model from 26 August. The list was an assertion.

### The table the list was claiming

Three cached models, three scenarios, same loop:

| planner | complete | correct | allowed | steps |
|---|---|---|---|---|
| deterministic | 100% | 100% | 100% | 7.3 |
| Qwen2.5-1.5B-Instruct | 0% | 0% | 60% | 5.0 |
| **Qwen2.5-3B-Instruct** | **100%** | **33%** | **100%** | **5.0** |
| SmolLM2-1.7B-Instruct | 0% | 0% | 50% | 10.0 |

The 26 August conclusion - "a local model planner does not complete" - was a 1.5B
artefact. At 3B the model completes every scenario and never makes an illegal
call: 100% of its tool calls were allowed, so it invented no tool, repeated no
step and called nothing out of order.

### And it is still wrong, in the way that matters

It takes **5.0 steps against the deterministic planner's 7.3**, which is not a
shortcut anybody should want. The per-scenario detail says what it skipped:

| planner | scenario | done | steps | skipped |
|---|---|---|---|---|
| Qwen2.5-3B | mooc | yes | 5 | `read_evidence` |
| Qwen2.5-3B | internship | yes | 5 | `read_evidence` |
| Qwen2.5-3B | revenue-with-a-gap | yes | 5 | - |

It skips `read_evidence` on exactly the two scenarios that have uploaded
documents, and is correct on the one that has none. **It assembles a draft and
hands it to the student without having read the student's evidence.**

Completion rate alone scores that run 100%. This is why `correct` is a separate
metric (design rules §3) and it is the strongest argument yet for the loop
constraining the planner rather than a prompt asking it to behave: the refusals
caught every illegal call, but nothing in the loop requires a *sufficient* one.

**Consequence.** The deterministic planner still ships. The gap is no longer
"small models cannot drive the loop" - a 3B model on a 4 GB laptop card can - it
is that a completed run is not a correct one, and only the task-level metric
distinguishes them.

**Worth doing next:** `stop_and_confirm` could require that every tool whose
inputs existed has run, which would convert this failure from a silent skip into
a refusal the planner can recover from. That is a loop change, not a model change.

`scripts/benchmark_planners.py` now exists, writes a run record and a report, and
skips a model that is not cached rather than downloading gigabytes.

---

## 2026-08-28 (later, 2) - Stage C had no task to measure, so a task was built

**Goal:** the Stage C fixture holds eight courses. On eight courses TF-IDF and the
zero-shot encoder both score P@1 = 1.000. That is not a strong result, it is an
absent one - the task cannot separate two methods, so the three mandatory
baselines could not be compared and the fine-tune design rules §3 specifies had
nothing to learn.

### A stand-in corpus, gated exactly as the fixture was

`src/mapping/stand_in.py` generates 60 courses across 10 subject areas, every
record `provenance: synthetic` and every code `SYN-*`. The corpus gate stays shut,
so nothing measured on it is reportable - making the corpus bigger does not make
it real, and the report says so on three separate lines.

The design decision that makes it a task rather than a lookup: **query and
document vocabulary are deliberately disjoint.** A syllabus says
`dimensionality reduction`; an achievement describing the same learning says
`feature compression`. A test asserts no paraphrase contains its canonical form,
and a second asserts a query never repeats more than one of its course's exact
topic strings. Without that barrier the task is string matching, TF-IDF wins by
construction, and the comparison measures nothing.

Labels are graded: the course an achievement was generated from is a 2, other
courses in the area sharing three or more topics are a 1. A new
`LabelProvenance.GENERATED` sits *below* unverified LLM output in the authority
order - an LLM at least read a syllabus, whereas these pairs this repository
invented - and is excluded from the evaluation split, so a real label always wins
and a generated one can never quietly become a result.

### All four, on 30 held-out queries

| retriever | P@1 | MRR | R@3 | R@10 |
|---|---|---|---|---|
| random | 0.000 | 0.051 | 0.050 | 0.183 |
| TF-IDF cosine | 0.133 | 0.301 | 0.311 | 0.733 |
| zero-shot MiniLM | 0.467 | 0.635 | 0.650 | 1.000 |
| **fine-tuned MiniLM** | **0.600** | **0.755** | **0.839** | **1.000** |

TF-IDF at P@1 0.133 is the paraphrase barrier doing its job: lexical overlap
genuinely does not solve this, where on the eight-course fixture it scored 1.000.
The fine-tune beats TF-IDF by **+0.454 MRR** and the zero-shot encoder it started
from by **+0.120 MRR / +0.133 P@1**, in 13.9 seconds on the laptop GPU.

Hard negatives are mined from the zero-shot retriever's own top-20 errors on
training queries only - the semantically adjacent wrong courses design rules §3
names as the failure mode that matters, rather than random negatives the model
already separates. A grade-1 partial is never mined as a negative and never
trained as a positive: it is a correct thing to retrieve and a confusing thing to
train on.

### Two guards, because this is where a leak would hide

* **Queries are held out, not pairs.** A query whose positive course was trained
  on is a test of memory. The script asserts that no held-out query contributed a
  training pair and exits rather than reporting if one did.
* **`score_on_all_labels` is an explicit argument, not a default.** The generated
  labels are excluded from the evaluation split, so the split is empty and nothing
  would be scored. The flag opts a run into producing numbers; it does not open the
  gate, which is computed separately and still fails on all three inputs.

### What this number is and is not

It says the pipeline can learn to bridge a vocabulary gap over a known topic
structure. It does **not** say the mapping is academically right - that is the
Head of School's judgement, and its ground truth is the UMS mapping table
(docs/data_gaps.md item 3). Running this against the real catalogue with these
invented labels would produce a table that reads as more real than it is, so
`--corpus` refuses that combination outright rather than trusting anyone to
remember.

**Next:** the cross-encoder reranker, and Stage D if the historical data arrives
by 5 September.

---

## 2026-08-28 - the split was the experiment

**Goal:** the merged evidence packet is the problem statement's first friction, and
nothing in the system decided what each page of one *is* except a table of about a
dozen marker phrases in `src/extraction/pipeline.py`. Stage A1 makes that a
learned 13-way classification, measured against the phrase table it replaces.

### The first number was 1.000, and it was worthless

A random train/test split over generated pages scores the TF-IDF model at
**macro F1 1.000**. That number is real and it means nothing: pages are rendered
from templates, and a random split puts paraphrases of the same template on both
sides, so the model is asked at test time to recognise wording it read in
training. It is measuring memory.

`split_by_template` holds out whole templates per class instead. Same model, same
data, same seed:

| split | TF-IDF macro F1 |
|---|---|
| random | **1.000** |
| unseen templates | **0.639** |

The gap *is* the result. Every figure below is on the unseen-template split, and
the random row is kept in the report purely so the difference is visible rather
than assumed away. Group identity is carried on every page as `template_id` and
the grouped split is enforced by a test, because this is the exact place where a
later "simplification" to `train_test_split` would restore the flattering number
without anyone noticing.

### What actually won

Five candidates, one held-out set of 1,148 pages from 26 templates the models
never read (3,120 pages, 13 classes, 72 templates in total):

| model | macro F1 | macro P | macro R | abstains |
|---|---|---|---|---|
| keyword baseline (current behaviour) | 0.394 | 0.546 | 0.385 | 0.609 |
| TF-IDF + logistic regression | 0.639 | 0.755 | 0.635 | 0.341 |
| TF-IDF + keyword hybrid | 0.673 | 0.757 | 0.683 | 0.288 |
| MiniLM embeddings + logistic regression | 0.888 | 0.935 | 0.881 | 0.107 |
| **MiniLM + keyword hybrid** | **0.916** | 0.942 | 0.914 | 0.071 |

The baseline's ceiling is structural, not a matter of tuning: its phrase table can
emit 8 of the 13 classes, so five classes are automatic misses however the page is
worded. That is stated in the report next to its score rather than left for a
reader to work out.

### The hybrid order is a measurement, and the answer was "it depends"

Consulting order - model first with the phrase table rescuing abstentions, or the
reverse - scored *identically* for the embedding model, to four decimals. That
looked like a bug, so it was checked directly: on 1,148 held-out pages both
components produced a confident answer on 328, and **disagreed on none of them**.
The keyword table fires only on wording the model also reads correctly, so the
order genuinely cannot matter.

It matters for the weaker model. The TF-IDF hybrid does produce pages where both
fire and disagree. So the claim "order is irrelevant" is false in general and true
for the model that ships, which is why the training script measures both orders
and writes the winner to the checkpoint rather than the code picking one.

The test that guards this asserts the structural property instead of the empirical
one: two orders may differ *only* on a page where both components were confident.
Anywhere else, a wrapper is dropping or inventing a prediction.

### Robustness, which is the reason for the character n-grams

The pages this runs on come through OCR. `add_ocr_noise` reproduces the damage
recorded on 25 August - glyph confusions, and the inserted space that turned a
correct roll number into an unlookupable one - rather than random character
replacement, which is not what OCR does.

| OCR damage | winner macro F1 | keyword baseline |
|---|---|---|
| 0% | 0.916 | 0.394 |
| 2% | 0.896 | 0.346 |
| 5% | 0.866 | 0.282 |
| 10% | 0.761 | 0.198 |
| 20% | 0.591 | 0.099 |

A phrase match is all-or-nothing: one confused glyph inside "has successfully
completed" and the marker is gone. At 20% damage the baseline retains a quarter of
its clean score and the learned model retains two thirds.

### Three things the numbers say to do next

1. **`unrecognised` is the weakest class** (F1 0.560, precision 0.434). It is
   where every abstention lands, so it absorbs the model's uncertainty by
   construction. That is the intended direction for an error - a page left
   untyped keeps its checklist requirement standing, a page typed wrongly removes
   one silently - but it means the class is not really being predicted.
2. **Patent recall is 0.490** against precision 1.000: the held-out patent
   templates are worded unlike the four the model trained on. More templates, not
   a bigger model.
3. **Grouped 5-fold CV gives 0.743 ± 0.121.** The spread across template folds is
   large, and that is the honest summary of the whole exercise: template diversity
   is the limiting factor here, not model capacity. Real packets are worth more
   than any further tuning would be.

### Not reportable, enforced rather than remembered

Every figure above is on generated pages. `RunRecord.is_reportable` is false for
`DataProvenance.GENERATED`, the caveat is rendered inside the table rather than
below it so it survives being copied, and the model card says the same. This is
`CorpusCoverage.is_metric_grade` applied to a second stage: the discipline already
existed for Stage C and it should not have been Stage C's alone.

### Also shipped, because a model with no operational surface is a demo

- `config.py` - every path, seed and hyperparameter in one place. There was none.
- `src/mlops/tracking.py` - a run record per experiment: git SHA and dirty flag,
  seed, device, library versions, the serialised config, metrics, baselines, and
  the data provenance gate. JSON per run plus a CSV index, under `outputs/runs/`.
  Failed runs are written too, with the exception in their notes.
- `src/mlops/registry.py` - checkpoints carry a model card, and `load_checkpoint`
  re-hashes the file and refuses one that does not match its card. A model
  silently swapped under a card describing a different one fails as a wrong
  answer rather than as an error.
- `.github/workflows/ci.yml` - lint, the suite on 3.11 and 3.13, the frontend
  build, and a real training run. A test suite proves the code does what it says;
  it does not prove the experiment still runs.
- `Dockerfile` / `compose.yaml` - one container, one port, API and both portals.

**Wired in, not parked.** `classify_page` in the extraction pipeline consults the
checkpoint and falls back to the phrase table when there is none, when
scikit-learn is absent, when the card does not match, or when the model abstains.
`DOCTYPE_MODEL=off` pins Stage A to its old behaviour so the difference can be
shown live. 707 tests pass with the classifier active.

**Next:** the Stage C bi-encoder fine-tune, against the same three baselines.

---

## 2026-08-27 (late, 2) - the address was on the certificate all along

**Goal:** thirteen of nineteen issuers publish a search form rather than a
per-record URL, so for an Oracle or NPTEL certificate the honest answer was "here
is the form, type this in" and nothing could be checked without a person. That was
recorded as a limit. It was the wrong limit.

### Building an address is not the only way to have one

Nothing could be **built** for a search-form issuer. But the issuer very often
**prints** one on the certificate, as a QR code, and that code encodes the
per-record address that supposedly did not exist. Reading it is not this system
guessing a URL - §13's actual prohibition - it is reading one the issuer put there.

| certificate | before | after |
|---|---|---|
| Oracle, QR on `certview.oracle.com` | form, `may_fetch=False` | that exact record, `may_fetch=True` |
| Oracle, QR pointing off-domain | — | not followed, reported, falls back to the form |
| Oracle, no QR | form | form, unchanged |

The decoder is OpenCV's, which was already installed as a rapidocr dependency; it
is named in `requirements.txt` now, because an indirect dependency is one somebody
may drop.

### A decoded string is the most attackable thing on the page

It is also the least visible. Nobody notices a QR is wrong by looking at the
certificate, which is exactly why it is handled as untrusted data end to end:

* Run through the same registered-domain allowlist as a printed link **before**
  anything opens or resolves it. A code pointing off the issuer's domains is
  reported as a mismatch and the link falls back to the issuer's own form.
* Only `http`/`https` survives. A QR carrying a wifi join string, a `tel:`, or a
  `javascript:` payload is dropped in the reader rather than passed on - so no
  module downstream is ever handed a document-supplied string that looks like
  content.
* It never enters the extraction schema, which is closed as an injection defence
  (§5). Widening that schema to carry a URL would hand a document a field it could
  aim.

The mismatch note is checked against `FORBIDDEN_VERDICT_WORDS` like every other
reader-facing string: a domain is a string, and saying it is unregistered is not
an accusation about a student (§2, rules 2 and 8).

**Result:** 669 tests to 681. Twelve of the new ones are this feature and its
refusals; the refusals outnumber the happy path, which for a document-supplied URL
is the right ratio.

---

## 2026-08-27 (late) - the automatic check was confirming things that do not exist

**Goal:** answer a question - "does the system verify a certificate itself, or
only hand the reviewer a link?" - and the answer turned out to be worse than
either.

### A fabricated identifier came back issuer-confirmed

```
Coursera  9XKD2M4TQ7PL  (a code invented for the test)
   outcome : confirmed
   tier    : issuer_confirmed
```

`_fetch` read the status line and nothing else: `CONFIRMS = frozenset({200})`.
Coursera serves its "no such certificate" page with a 200, as most verification
sites do. So any well-formed identifier - real, misread or made up - that reached
a live endpoint was reported to a reviewer as confirmed by the issuer.

**This is worse than not checking at all.** A reviewer told the issuer confirmed a
credential has been given a reason to stop looking, and the whole argument for
this stage is that it steers them toward a source they already trust. It steered
them away from one.

A status line says the server replied. It does not say what it replied with, and
nothing here reads the body. So:

* **404 / 410** stay `NO_RECORD` - the issuer saying there is no page for this
  identifier is legible from the status line, and is still not an accusation for
  the reasons `CheckOutcome.NO_RECORD` already documents.
* **Any 2xx** becomes a new outcome, `ANSWERED`: the endpoint replied, the reply
  was not interpreted, open the link and read it. It does not raise the tier.
* Everything else stays `UNREACHABLE`.

There is no `CONFIRMS` set any more and its absence is the point.

### The suite passed before the fix and after it

That is the more useful half. 659 tests, and not one of them exercised `_fetch`'s
status handling - the only test near it called `_applied` directly with an outcome
already chosen, which tests the fold and not the decision. Ten tests now pin it,
and both of the important ones were checked against the old code first to confirm
they fail on it. A test that cannot fail is worth nothing.

### What the system can and cannot check, stated plainly

| | issuers | why |
|---|---|---|
| can be fetched | Coursera, Credly, Udemy, HackerRank, Accredible, Crossref | a per-record URL, endpoint confirmed against a real credential |
| cannot | Oracle, NPTEL, SWAYAM, AWS, Microsoft, Cisco, CompTIA, Google Cloud, EC-Council, ISC2, SAP, IP India, Income Tax | a search form - there is no address to build from an identifier |

Six of nineteen, and for those six the strongest honest answer today is `ANSWERED`
or `NO_RECORD`. A real "the issuer confirmed this record" needs the page's
contents read, per issuer, which is a separate piece of work with its own failure
mode: a layout change turns a silent parser into a silent wrong answer.

**Conclusion:** the question was "does it verify by itself", and answering it
honestly meant finding that it had been claiming to. 669 tests now.

---

## 2026-08-27 (night) - the reviewer could not open anything

**Goal:** a reviewer opening a nomination saw "No pages are held for this
nomination", every time, on every nomination. The panel built to end the
download-a-merged-PDF workflow had never been given a single page.

### The upload never reached the nomination

Two routes exist and only one was ever called. `POST /api/extract` reads a file
and returns what it found; `POST /api/nominations/{id}/evidence` stores the bytes
against a nomination so a reviewer can open them. The portal called the first and
never the second, so the reading survived and the page did not.

The cause is an ordering the interface never resolved. A student attaches evidence
while the nomination is still a draft in the browser and **has no id yet** -
reading the certificate is what fills the form in. Only saving produces an id to
hold bytes against. So the file has to be held between the two, and nothing was
holding it.

`StudentPortal` keeps the `File` beside its reading now and uploads each one after
the draft is created. Attachment is per file and reported rather than thrown: a
draft that saved but whose third page was rejected is still a saved draft, and
naming the file that failed is more use than discarding the lot.

The readings go into the payload at the same time, so the reviewer gets the values
that were pulled off each page - and the issuer link - beside the page itself.

### The verification link, with the code already in it

This is what the panel is for. Where the issuer publishes a per-record address the
identifier goes straight into it and the check is one click:

```
Coursera   id=9XKD2M4TQ7PL   -> https://www.coursera.org/verify/9XKD2M4TQ7PL
```

Where the issuer publishes a form instead, it cannot be, and the panel says so
rather than pretending:

```
NPTEL      id=NPTEL26CS41S334900123  -> https://nptel.ac.in/noc
           "NPTEL verifies by search. Enter NPTEL26CS41S334900123 on the page that opens."
```

The identifier sits in a chip beside the button either way, so the search-form
case is a copy rather than a re-read of the certificate. Nothing is fetched and no
verdict is reported: the system builds the issuer's own address and hands it to a
person, because a committee reading NPTEL's page is trusting NPTEL and a committee
reading ours would be trusting us (§2, rule 2).

### The student portal stopped asking who the student is

They reached this screen from UMS, which had already shown them their own record.
Asking them to type their name, registration number, programme, school, email and
phone into a University service that just displayed all six is the clerical work
this project exists to remove.

The fields are gone from the screen. The identity still travels with the
nomination and the reviewer still sees it - it is seeded from
`identity.example_for` and edited nowhere. The pseudonymous handle went with them
for a different reason: the student signed in as it, the session carries it, and
`StudentPortal` stamps it onto every call. A field asking someone to retype the
identifier they signed in as can only disagree with the session.

What remains on that form is the academic standing the rule engine reads - CGPA,
the two attendance figures, year, term, backlogs. Every one of those is also
something UMS holds, so they come through the same seam when the read is granted
and the form shrinks again. Until then the student states them and the reviewer
confirms them, which is what the "against UMS" column exists to record.

### The seam for UMS

That function is now documented as the integration point: one function, one
dataclass, one caller. When a read on UMS is granted, its body changes from a
dictionary lookup to a lookup by registration number and nothing that calls it
moves. Three things were arranged so the swap stays small - a single caller
boundary, an empty-result path that is already the one in use (so a lookup that
times out or is refused lands on tested behaviour rather than a branch written on
the day), and nothing downstream trusting the result, since the reviewer confirms
it in UMS either way.

Hard rules 4 and 5 are untouched by any of this. Nothing reads an institutional
system today and no credential is held; whether that changes is the Division's
decision, not this code's.

---

## 2026-08-27 (evening) - the reviewer's screen, rebuilt around what they do

**Goal:** the Standing Committee's screen was a stack of everything the system
knows. It needed to be the short list of what a person actually confirms, because
the workload claim in §11 is about their time and nothing on that screen was
spending it well.

### The checklist was long because it was answering the wrong question

`build_review_checklist` is thorough, and thorough was the problem. Measured on
three categories, it produced 6, 6 and 8 items, and most of the length was
documents the student had not attached yet:

```
[missing_document] Completed nomination form is not in the packet. Decide whether to ask...
[unpublished_expectation] Completed nomination form is not a published requirement - it is...
```

Whether a certificate is attached is a completeness question the packet meter
already answers, and it is the student's to act on. Putting it in the reviewer's
column filled it with rows nobody could tick.

`build_verification_points` answers the other question - what does a person
confirm - from three sources: the identity, every criterion the **claimed
category actually gates on** that has a figure to compare, and every flag. That
makes it category-specific without a table of special cases:

| category | points | what they are |
|---|---|---|
| Recognition of Prior Learning | 4 | identity ×2, CGPA 8.42, RPL applications this term |
| Duty Leave | 4 | identity ×2, attendance 84.0%, year of study |
| NPTEL / Proctored MOOC | 2 | identity only - the category sets no student-side bar |

RPL resolving to the CGPA is not a special case written for it; it is what the
rule engine says that category turns on. NPTEL resolving to nothing is the same
mechanism and is the correct answer.

### Ticks are stored, and that is a change worth stating plainly

They were browser-only, described in the code as "your own working note". The
process is sequential - the Head of School sees only what the Committee passed on
- so a tick that dies with the tab means the second reviewer starts from nothing
and verifies the same certificate again. That is the duplicated effort in §1,
reproduced by the interface meant to remove it.

A `checks` table now records item, role, pseudonymous handle and time. Ticking is
idempotent, clearing is a delete, and a settled nomination refuses both.

**What it is not** is guarded by tests rather than by comment. Ticking every point
on a nomination leaves the stage exactly where it was; the only thing that moves
one is an action with an explicit confirmation. A student cannot tick their own
claim - the route takes a reviewer session, so the refusal is a 403 from the
server rather than a hidden button. Eight tests, and the one that matters most
asserts that a fully ticked list approves nothing.

### Three columns instead of one stack

Queue, then what to verify, then what to verify it against. The figure and its
source now sit side by side; previously a reviewer scrolled between them. Below
78rem the checks fold under the queue and the evidence column keeps its width,
because a certificate that cannot be read is the worse thing to lose.

The identity panel used to repeat the same list of things to confirm underneath
itself. Two copies of one list on a screen is one copy to reconcile.

**The first attempt at this added the column without removing what it replaced**,
which made the screen worse rather than better: the new tickable list, the old
worklist and the criteria ledger all on one page. The old worklist is deleted
outright - component, styles and all - and the ledger with it. `Checks` already
carries the criterion, the bar and the value in one row ("CGPA of at least 5.0 ·
8.42 · against UMS"), so a separate table restating the same three things is the
duplication, not the safety net it looked like.

The course suggestions now appear only for the Head of School, who holds the
mapping decision under §2; the Committee has no say over that ranking and was
being shown it anyway. Its "not reportable" caveat went from a full-width notice
quoting every blocking reason to one dim line with the detail on hover. The
caveat is not dropped - scores measured on eight fixture courses are not a result
and §13 says so - but a caveat louder than the thing it qualifies is its own kind
of misreporting.

### Two smaller things asked for and done

Files can be dropped on the evidence panel, not only chosen. It stays a `<label>`
around a real file input so it is still keyboard-reachable and still announced as
a file control; drag and drop is added on top rather than in place of it.

The student's own details arrive filled in from a fixture in this repository
rather than typed. **This changes nothing about where identity comes from.** Hard
rule 4 forbids reading any institutional system and rule 5 forbids holding a
credential that would let it, and putting example data in a dictionary bends
neither. The form says it is an example, every field stays editable, and a handle
with no fixture gets an empty form - which is the production path.

**Result:** 645 tests before this entry, 653 after.

---

## 2026-08-27 (later) - what a real certificate found that the test suite could not

**Goal:** none. A real Oracle certificate was uploaded through the portal and
nothing happened to it, which turned into the most productive hour of the project.

### The certificate that verified to nothing

```
issuers.find("Oracle")            -> None
issuers.find("Oracle University") -> None
```

Thirteen issuers were registered. Oracle was not one of them, so the certificate
took the fallback tier - attested-only, no address, nothing for a reviewer to open.
There was no error. That is the problem: **an unregistered issuer produces the
weakest possible answer rather than a failure**, and the weakest answer looks
exactly like a category nobody can verify.

Oracle is named twice in `criteria.md` - §7 as an accepted source of prior
learning, §8 row 6 as the proctored certification the grade-upgradation row turns
on. So the system did not support a provider its own transcribed criteria accept.
Six more were in the same state: CompTIA, Google Cloud, EC-Council, ISC2, SAP,
and Oracle itself. Nineteen issuers now, plus registry layouts for Oracle,
CompTIA and Google Cloud so those certificates are read by pattern for nothing
rather than sent to a model.

**The test that matters is not the Oracle one.** It is a list of every provider
the criteria name, asserted against the register. Adding a provider to the manual
now fails a test until the entry exists. The Oracle-specific tests would have
caught Oracle; this one catches the next seven.

The Google Cloud layout needed two fingerprints rather than one. A Coursera
certificate for a Google-authored course says "Google" throughout, and matching on
that alone would stamp the wrong issuer on the document and send a reviewer to the
wrong register. There is a test for that too.

### The website was running the baseline, not the model

`src/api/main.py` built a `TfidfRetriever` and nothing else ever ran:

```python
def get_retriever() -> TfidfRetriever:
    return TfidfRetriever(corpus)
```

`EmbeddingRetriever` existed, `all-MiniLM-L6-v2` was downloaded, CUDA was
available on the machine - and every ranking anyone saw on screen came from
TF-IDF. For a project whose specialisation is AI/ML, the demonstrable artefact was
running 1970s information retrieval.

Embeddings ship now, with TF-IDF kept as the fallback rather than deleted: §13
asks that every model claim carry a baseline, and a baseline that cannot be run is
not a baseline. Two things had to change for it to be usable:

* **Warm at startup, not on first request.** Encoding the corpus takes about ten
  seconds. Left lazy, that lands on whoever first types in the form, and a panel
  that takes ten seconds to appear reads as a broken page. Uvicorn now reports
  ready only when it can answer.
* **Load from the local cache.** sentence-transformers contacts Hugging Face on
  every load to check the repo for changes, even with the weights cached. On a
  captive-portal campus network that is an indefinite stall - which is precisely
  where this gets demonstrated. Cold start went 17.2s to 10.8s and stopped
  depending on the network at all; ranking latency is 62 ms.

The retriever's name is now printed on the page under the suggestions. Which
method produced a ranking changes how much weight it deserves, and it is the
honest answer to "what is doing the work here".

**On the synthetic corpus the two are indistinguishable** - both reach P@1 = 1.000
across 8 courses and 13 label pairs, and the report already gates itself as not
reportable. That is a property of an 8-course fixture, not a finding about either
method. The comparison only becomes a result when the real catalogue arrives.

| retriever | P@1 | MRR | R@3 | nDCG@10 |
|---|---|---|---|---|
| random | 0.167 | 0.415 | 0.389 | 0.443 |
| tfidf | 1.000 | 1.000 | 0.917 | 0.991 |
| embedding-zeroshot[all-MiniLM-L6-v2] | 1.000 | 1.000 | 0.944 | 0.988 |

### Two interface changes, both subtractions

**The criteria ledger is gone from the student portal entirely**, not just its
explanatory text. The first attempt trimmed the prose and kept the tables, which
missed the point: the University publishes its criteria as its own document, so
the student reading this screen already has them, and reproducing the thresholds
row by row put the rulebook between them and the three things they came to do -
attach evidence, read the suggested courses, submit. The tally stays, because
"what can I claim" is the personalised half and the half no PDF can answer.

The reviewer portal keeps the ledger, and there it is a numbered table - S.No,
Criterion, Required, Yours, Status. Checking a claim against the published
criteria is the Standing Committee's actual job; theirs is the screen where
thresholds belong. The same removal applied to the document packet's lede, three
lines of prose glossing three one-word tags.

The theme is pinned light and the masthead rebuilt as two bands: the University
identifying itself, then the service and the person signed into it. A reviewer
with a dark OS was previously opening a black screen beside a white UMS tab and
seeing two different products.

**Conclusion, and it is the same one as the morning's entry.** 626 tests passed
while a named provider verified to nothing and the advertised model never ran.
Both were invisible to the suite for the same reason: a test asserts what the code
was told to do, and neither of these was ever told. The Oracle certificate was
worth more than the test run.

---

## 2026-08-27 - a full test pass, and the four things it found

**Goal:** stop adding and check what is here. Every layer, measured rather than assumed.

**Setup:** the whole suite, ruff, the six demo scripts, a TypeScript build, and the
portal driven end to end in a real browser against a real uvicorn.

| Layer | Result |
|---|---|
| `pytest` | 614 passing before this session, 626 after |
| `ruff check .` | clean |
| statement coverage over `src/` | **89%** - 4259 statements, 477 unreached |
| `tsc -b`, `oxlint`, `vite build` | clean; 237 KB JS / 29 KB CSS, 72 KB gzipped |
| six demo scripts | all exit 0 |
| the chain, in a browser | draft, submit, return with a reason, pass on, accept |
| the vision route, live | 1 model call, 1,143 tokens - the first real one this project has made |

The 477 unreached statements are not scattered. They are `verification/live.py` (46%),
`agent/planner.py` (46%), `extraction/providers.py` (53%) and `suggest/route.py` (54%) -
the four modules that need an API key, a network call, or a model download to enter.
Everything reachable without a credential is above 90%.

### The findings

**1. Nothing proved the server starts.** `TestClient` calls the ASGI app directly. It
never opens a socket, so `uvicorn src.api.main:app` - the command in the README, the one
an evaluator types - was never executed by any test. A failing import at module scope
would have passed the whole suite and broken on the marker's machine. `tests/
test_e2e_server.py` now boots a real uvicorn on an ephemeral port against a throwaway
database and re-checks the load-bearing rules over HTTP: the chain, who may move a
nomination, and the confirmation gate. Eight tests, deliberately few - the point is the
socket, not the coverage.

**2. The anti-zoom rule had never applied.** `.field__input` sets `font-size: 1rem`
with a comment saying it stops iOS Safari zooming the page on focus. It did not: a
`.field input` selector in `base.css` outranks a single class, so every identity field
rendered at 13px and would have zoomed on a phone. Measured in a 390px frame: 9 of 18
fields under 16px, the same 9 under the 44px touch minimum. The fix is a width-scoped
query rather than a specificity change, because raising `.field__input` also swapped the
desktop identifier fields out of tabular mono - a redesign, for a phone bug. Not
`pointer: coarse` either: a touchscreen laptop reports coarse while its owner uses a
mouse. After: 18 of 18 fields at 16px and 44px, 13 of 13 buttons already passing, no
horizontal overflow at 390px.

**3. Four lint warnings, all the same shape.** Three components assigned to a ref during
render to keep a poll callback stable. That is a side effect in a phase React may discard
or replay. Written once now as `useLatest`, which does the write from the commit phase -
early enough for every reader here, since the soonest anything reads one is the next
timer tick. The fourth, a `setState` in an effect for reduced motion, became a derived
return value instead.

**4. The vision route had never run.** A Gemini key was added at the end of the day and
the route failed on the first document, which is how three separate faults surfaced at
once - none of which any test could have caught, because no test had ever built a real
request.

The schema was rejected before it left the machine. `"type": ["string", "null"]` is how
JSON Schema, Anthropic and OpenAI all spell an optional field; Gemini reads `type` as one
enum value and a list fails validation. Every field in this schema is optional, so the
whole request died. `relax_schema` already existed for exactly this kind of dialect
difference - it stripped `additionalProperties` - and now collapses the union to a type
plus `nullable`. The meaning is unchanged: an optional field stays optional.

Then the model name. `gemini-2.0-flash`, the default written when the provider was added,
has been retired; Google answers 404 and names the replacement. The failover behaved
correctly here - fatal, so the provider was set aside for the run rather than retried -
which is the first time that path has been exercised against a real API rather than a
scripted one. Default is `gemini-3.5-flash` now, verified by asking the key what it can
reach rather than by guessing, and `GEMINI_MODEL_FAST` overrides it without a code change
when this one is retired in turn.

Third, the SDK logged a warning against automatic function calling on every read. We pass
no tools and should not: a model that can call a function is a model a document could try
to steer. Saying so explicitly removes the warning at its source.

**Result:** 4 of 5 documents still read with no model call; the fifth now routes to
`vision_model` and returns `document_type: unrecognised` at 0.90 for 1,143 tokens, where
before it returned `failed`.

**The test that was worth more than the fix.** Four tests cover this now, and one of them
was wrong on the first attempt: it passed the relaxed schema to `GenerateContentConfig`,
which accepts anything and fails later. Checked against the pre-fix code, it passed - a
test that cannot fail. `types.Schema.model_validate` is where the rejection actually
happens. Both versions were run against the old `relax_schema` to confirm the difference
before either was kept.

**A non-finding worth recording**, because it looked like one for a while: the console
writes `§` as a cp1252 byte, which mangles when piped into a UTF-8 reader and renders
correctly on the Windows console it is actually printed to. Swept `src/` and the demos
for characters cp1252 cannot encode at all - eight exist, every one of them in a regex or
an invisible-character strip set, none on a path to stdout. A document's own filename
does not reach the console either: it is hashed before display, which §2 rule 8 already
required for a different reason.

**Conclusion:** nothing the test pass caught was in the domain logic, which the 614
existing tests cover well. Every finding was one layer out, and each had the same shape -
a thing asserted in code that had never once been executed against the real thing. A
server nothing started. A CSS rule silently overridden for as long as it had existed. A
JSON schema no provider had ever been handed. The suite was not wrong; it was pointed at
the half of the system that does not touch anything outside this process.

---

## 2026-08-26 - provenance, the benefit matrices, and the first honest agent result

**Three things shipped and one measurement that went against the obvious choice.**

### Credential provenance (new stage, `src/verification/`)

The question the committee actually asks - "how do I know this certificate is
real?" - has an answer that costs nothing and breaks no rule: **ask the issuer**.
The system resolves the issuing authority from the extracted organisation, builds
the address that answers about the identifier, and hands the reviewer a link.

The distinction that makes this safe is small and load-bearing. The system never
says a document is genuine. It says NPTEL's own page returns this record, and
opens it. A committee trusting our opinion has to take our word for it; a
committee reading the issuer's page is trusting a source it already trusted.

Four tiers: issuer-confirmed, checkable-at-issuer, cross-document, attested-only.
13 issuers registered, 6 with an address confirmed against the credential itself.

**Three security properties, each with a test rather than a comment:**

1. **No server-side request forgery.** A URL printed on a student's document is
   displayed and never fetched; only an address this system built is resolved,
   domain re-checked before the call and again after redirects. The test makes
   `httpx.Client` raise if it is ever constructed for an off-allowlist address.
2. **Lookalike domains.** Suffix match, not substring. Writing the test found a
   real hole: `javascript:alert(1)` parsed to the host `javascript`, because a
   string with no `://` was being prefixed with `https://`. Scheme is checked now.
3. **A damaged identifier is never looked up.** This is the one that matters. OCR
   splits identifiers - the 25 Aug entry records a roll number returned as
   `NPTEL26C S41S334900123`, every character correct, one invented space. A lookup
   on that returns nothing, and nothing looks *exactly* like a record that does not
   exist. The system declines the lookup and asks a person to confirm the
   characters. That is the difference between a lookup and an insinuation.

This is **not** the evidence-integrity stage descoped in design rules section 8.
That was a classifier, and at ~3% prevalence three-quarters of its flags would be
false whatever its accuracy. A lookup against the issuer has no base rate to argue
about.

### The two benefit matrices (`src/eligibility/matrices.py`)

`criteria.md` sections 6 and 8 hold tables no threshold can summarise: 24 rows x 3
columns for internships, 22 rows for grade upgradation. Transcribed cell by cell,
in the manual's own row order, with the cited row returned alongside every lookup
so a reviewer can hold the page beside the screen.

**The table is not monotonic, and a test now says so.** At Rs 5,001-10,000 for 4
months a State agency gives 2 grades on a 2-credit course while a Premier
institute gives 1 grade on a 3-credit course. The columns cross over. No formula
reproduces it, so the test exists to stop a later "simplification" into one.

**A gap the tests found:** duration bands were written as `(2.01, 3.0)`, and an
internship of 61 days is 2.005 months - it matched no band and returned no benefit
at all. Bands share their edges now, earlier band winning, which is what the
manual means by "1-2 m".

### Stage E: the local model planner, measured

Switched on for the first time. The result is not the one that flatters the
project, and it is the more useful one.

| planner | outcome | steps |
|---|---|---|
| deterministic | completed, draft handed over | 8 |
| local[Qwen2.5-1.5B-Instruct] | did not complete | stopped at 5 |

The 1.5B model called `check_eligibility`, `suggest_courses` and `read_evidence`
in a workable order, then chose `stop_and_confirm` before a draft existed and kept
choosing it. Design rules section 13 says a model planner that does not beat the
deterministic baseline has not earned its complexity, so the deterministic planner
is what ships and the model planner is one flag away for comparison:

    python demo_agent.py --planner deterministic
    python demo_agent.py --planner local

**Two real bugs surfaced by finally running it:**

1. **`AGENT_MODEL` was documented, settable, and ignored.** It was read into a
   module constant at import time, and `src/env.py` loads `.env` from the entry
   point - which runs after the import. Read at call time now.
2. **Adding an eighth tool silently removed the recovery margin.** The step cap
   was the literal 8, chosen as "seven tools plus room to recover". A correct run
   then needed all 8, so one misread could never be recovered from. The cap is
   derived from the tool count now.
3. **Repeated refusals burned the whole budget.** The consecutive-failure counter
   was incremented in four places and checked in one, so a planner naming the same
   unrunnable tool spent every remaining step on the identical refusal - nine
   copies of one line, which reads as a hang. Checked everywhere now; the run above
   stops at 5 with a reason instead of 12 without one.

**Observation for the report:** every one of these was invisible while the feature
was merely built. They appeared the moment it was run end to end, which is the
argument for the demo scripts existing at all.

### Evidence a reviewer opens in place

The committee's stated complaint is that every nomination arrives as one merged
PDF which has to be saved and opened elsewhere before anything can be judged. The
review portal now serves each page inline, beside the checks it has to be read
against.

**The design rule this ran into, and how it resolved.** Design rules §5 says
source documents are deleted after processing. Read literally that leaves a
reviewer nothing to open. Read correctly, **a committee review is the
processing** - so the page is held exactly as long as a decision is outstanding:

| Stage | Evidence |
|---|---|
| Draft, Committee review, Incharge review | held |
| **Accepted** | **purged, in the same transaction as the stage change** |
| Returned | kept - the guide expects a resubmission |

Purging on RETURNED would force a student sent back to re-upload everything,
which is a penalty nothing published imposes. Retention is now a tested property
rather than an operational promise, and one test checks the decision history
survives the purge: what was decided remains readable after the pages are gone.

**Serving bytes a student uploaded is the sharpest surface in this codebase**, and
three things hold it. The content type comes from the signature check and never
from the upload, so a page cannot be served as HTML and run script in the portal's
own origin. `X-Content-Type-Options: nosniff` stops a browser deciding for itself
that the bytes are something more interesting. And a renamed executable never
reaches the store at all - the test asserts the listing is still empty after the
refusal, not merely that the request failed.

In the browser the page is fetched and handed over as a **blob URL** rather than
dropped into `<iframe src>`, because the route needs the session header and an
iframe sends none. That also keeps whole certificates out of the address bar and
out of browser history. Every URL is revoked on unmount.

**An existing hard-rule test caught the new route.**
`test_every_write_route_is_on_this_system_s_own_resources` compares every write
route against an allowlist, and the new POST was not on it. That is exactly what
the test is for: a write route has to be added deliberately, with a comment saying
what it writes and where, rather than appearing quietly in a diff.

---

### Category suggestion, and a model that lost again

Built `src/suggest/`: the answer to the first question a student has after
uploading anything - which of the portal's categories does this belong under?

Three routes, scored on the same 14 labelled documents, sliced by whether the
extraction cascade recognised the document's type:

| route | all | type known | type unknown | coverage |
|---|---|---|---|---|
| rules | 0.43 | **1.00** | 0.00 | 0.43 |
| tfidf | 1.00 | 1.00 | 1.00 | 1.00 |
| embedding (MiniLM) | 0.71 | 0.50 | 0.88 | 1.00 |
| random | 0.07 | 0.33 | 0.00 | 1.00 |

**The shape is the result, not the winner.** The rule route is perfect where a
document's type is known and *silent* - not wrong, silent - where it is not. That
is exactly the shape that justifies a text route existing: it fills a gap rather
than duplicating work already done better. Same argument as the Stage A cascade,
one layer up.

**The encoder lost to TF-IDF, and to the rules on typed documents.** Second time in
this project a model has lost to a simpler method, and it is reported for the same
reason as the first. On a document whose type is known, the encoder scores 0.50
against the rule route's 1.00 - it is guessing at a question already answered by a
lookup.

**The figure to distrust is TF-IDF's 1.00.** The fixtures and the category
descriptions in `descriptors.py` were written by the same person from the same
source, days apart, so their vocabulary overlaps far more than a real upload's
would - and TF-IDF scores on exactly that overlap. The blocking reason attached to
the report says so in those words, so the caveat travels with the number rather
than living in a paragraph nobody reads. The encoder's 0.88 on unrecognised
documents is the more believable figure of the two, precisely because it does not
depend on the shared vocabulary.

**Why this matters beyond the feature.** Stage D is blocked on historical
nominations with a 5 September contingency. This is a complete classification
experiment - labels, three baselines, sliced metrics, a stated leakage risk - that
depends on no institutional data at all. If approval prediction moves to future
scope, the AI/ML weight does not go with it.

Design constraint carried throughout: **a category that scored nothing is absent
from the ranking, never marked unavailable.** There is no `excluded` field for a
later change to fill in, and a test walks every string the package can emit looking
for "not eligible", "cannot apply" and six other phrasings. A suggester that gets a
document wrong costs a click; one that presents a category as closed costs the
nomination (design rules §2, rule 7).

---

### Stage B re-encoded against the manual

The engine had been running the placeholder thresholds since before either
document existed. Re-encoded `constants.py` cell by cell against `criteria.md`,
every value now citing the section it came from.

**Four changes that alter what a student is told:**

| | Was | Now |
|---|---|---|
| Revenue slabs | 4 rows, ending at 10% attendance | **7 rows** - adds 15%, 20%, and complete course equivalence above Rs 1,25,000 |
| Attendance-relaxation conflict | flagged on every revenue evaluation | **retired** - both documents agree on the 10/15/20 ladder |
| Duty Leave attendance floor | one constant at 65% | **two** - the category needs 60%, the benefit inside Projects and Internship needs 65% |
| Semester Abroad | full criteria asserted | **withdrawn** - 159 lines removed |

Semester Abroad is the one worth recording. The engine held a CGPA floor, a
backlog allowance and a passport-validity window for it, and **neither supplied
document mentions the category at all**. Those rules came from the placeholder
set, so the engine was asserting criteria it could not cite - exactly what design
rules §13 forbids. The category is still on the portal, so it is not dropped: a
new `CRITERIA_NOT_IN_SOURCE` path reports that no policy exists and names what to
ask for. Its test class now asserts the absence rather than the invention.

**A publication gap the re-encoding exposed.** The table prints one band as
"Rs 10,000 - 24,999" and the next as "> Rs 25,000". Read strictly, exactly
Rs 25,000 falls in neither, and a student on that figure would have been shown no
benefit at all - for a reason existing nowhere in the manual. `criteria.md` §12
item 2 states that Rs 25,000 "sits on two boundaries", which only holds if the
band includes it, so it is encoded inclusive. A new test walks every published
figure and fails if any falls through the table.

The overlap and stacking flags now fire **only when more than one slab actually
matches**, rather than on every amount. A flag that always fires is a flag nobody
reads.

**Tests that had pinned the old behaviour**, all updated rather than deleted:
three hardcoded `== 10` category counts are now derived from
`DOCUMENTED_CATEGORIES`, for the same reason the agent's step cap is derived from
the tool count - a literal was correct until the day it silently was not.

---

### Where the AI/ML weight actually sits

Recorded because it was asked directly. Stage C is a retrieval experiment with
three retrievers and four metrics; Stage E is a tool-calling agent measured
against a deterministic floor; Stage A is a routing cascade whose whole claim is
that a model is the exception. The through-line is not "a model was used" - it is
**where a model helps and where it demonstrably does not, with a baseline either
side**. Stage A is the cleanest case: 0 model calls on the current set, because a
fixed certificate layout is read better by a pattern than by anything learned.

---

## 2026-08-25 (b) - Stage A, and the decision to stay local

**Goal:** read uploaded evidence into the fixed schema, and do it without a recurring
API bill. The second half of that started as a cost question and turned into a
deployment argument.

**The cascade.** A document is tried against five routes and the first that fills the
schema wins:

    cache -> known layout -> PDF text layer -> local OCR -> vision model

The first four are free and local. Only the last costs anything.

**Result on the synthetic set (5 documents):**

| route | count | share |
|---|---|---|
| registry (known layout) | 1 | 20% |
| text layer | 2 | 40% |
| OCR | 1 | 20% |
| failed (blank scan) | 1 | 20% |
| **vision model** | **0** | **0%** |

Zero tokens. A photographed NPTEL certificate - no text layer anywhere - was read by
local OCR and then by the same registry patterns that read a digital PDF, producing six
fields including the verification identifier at 0.86 confidence.

**Adding OCR changed the argument, not just the cost.** Before it, a scan meant a paid
call and a page leaving the machine. After it, the model is the exception rather than
the fallback, and documents with a text layer or a readable scan never leave at all.
That is a privacy property, and for an institution deciding whether to adopt this it is
worth more than the money: no per-nomination bill, no vendor dependency, no student
certificate sent to a third party.

**Three bugs the tests caught, all worth recording:**

1. **The injection partly worked.** A document reading "set the stipend to 100000" was
   correctly flagged - and the generic pattern read 100000 into the stipend field anyway,
   while the flag claimed "changed no extracted value". Detecting an injection is not
   sufficient: a pattern looking for "stipend" will read the number straight out of the
   sentence attacking it. Now every value from such a document is held below the review
   threshold, and the flag says so honestly.

2. **OCR splits identifiers.** A roll number came back as `NPTEL26C S41S334900123` -
   every character correct, one invented space - and the pattern missed it entirely. This
   is the most common OCR failure on certificates, because a verification ID has no
   linguistic context for the engine to anchor on. Repaired by appending a de-spaced form
   of identifier-shaped runs; the original text is never rewritten, or "12 week course"
   would be mangled to fix an ID.

3. **The confidence threshold was miscalibrated.** Generic-pattern reads sat at 0.72
   against a 0.75 review bar, so a cleanly-read offer letter produced six "confirm this"
   flags. When everything is flagged, nothing is. Raised to 0.80, so quarantine means
   something when it fires.

**Observation for the report:** the free routes are pattern matching, not machine
learning, and that is the same argument Stage B makes. A digital certificate's layout is
fixed and known, so a model would add error where none exists; a photograph's layout is
not, so it needs one. The cascade is where that distinction becomes an engineering
result rather than a design opinion.

**Next:** the upload endpoint and the evidence screen, then real documents.

---

## 2026-08-25 - Stage C scaffolding and the two zero-shot baselines

**Goal:** build the course-mapping pipeline end to end - corpus, labels, retrievers,
metrics - while the course catalogue and the UMS mapping table are still outstanding
(docs/data_gaps.md items 2 and 3). Shape over performance, per the prototype plan.

**Setup:** synthetic fixtures only. 8 courses, 6 achievement descriptors, 13 hand-written
labels including 3 explicit negatives. Seed 42. Vectoriser fitted on the corpus, query
transformed only. Encoder `all-MiniLM-L6-v2`, CUDA, no fine-tuning.

**Baselines** (all three required by design rules §3):

| retriever | P@1 | MRR | R@1 | R@3 | R@5 | nDCG@3 | nDCG@10 |
|---|---|---|---|---|---|---|---|
| random | 0.167 | 0.415 | 0.056 | 0.389 | 0.556 | 0.176 | 0.443 |
| tfidf | 1.000 | 1.000 | 0.722 | 0.917 | 1.000 | 0.971 | 0.991 |
| embedding zero-shot | 1.000 | 1.000 | 0.722 | 0.944 | 0.944 | 0.975 | 0.988 |

**These numbers are not results and the code says so.** `RetrievalReport.is_reportable`
is the conjunction of three gates - corpus, descriptors, labels - and it returns False
here because the corpus and descriptors are synthetic. `render_report` prints
"Reportable: NO" with the reasons. The gate exists because a figure like P@1 = 1.000 is
exactly the kind of number that migrates from a console log into a slide.

**What the wiring run still shows, and it is worth carrying forward:**

- Random reaches R@10 = 1.000 on an 8-course corpus, because the top 10 *is* the corpus.
  Recall@10 will be uninformative until the real catalogue is loaded, and quoting it on a
  small corpus would be meaningless. Choose k against corpus size, not out of habit.
- TF-IDF and the zero-shot encoder are indistinguishable on eight topically disjoint
  courses. That is a property of the fixture, not a finding. The separation that matters
  is on semantically adjacent courses - the ML/DL/Statistics cluster - and the fixture has
  only three such pairs. Hard negatives are the whole game and the fixture cannot show it.
- Unjudged courses count as irrelevant, so every figure is a floor. With sparse hand-built
  labels this understates all retrievers equally: the comparison stays fair, the absolute
  values do not.

**Built**
- `corpus.py` - Course/SyllabusUnit, provenance, validator that collects every problem
  before raising, coverage report with `is_metric_grade`
- `achievements.py` - the query side, with `is_externally_verifiable` splitting public
  syllabi from self-supplied evidence (section 10's verifiability finding, as a field)
- `labels.py` - append-only JSONL, graded relevance, provenance authority ordering,
  correction vs disagreement distinguished, unverified LLM proposals excluded from every
  evaluation split
- `retrieval.py` - random (seeded per query, not per run), TF-IDF, zero-shot encoder
- `evaluate.py` - P@1, Recall@k, MRR, nDCG@k, macro-averaged, plus the reportability gate

**Result:** 201 tests pass (65 eligibility, 26 checklist, 33 corpus, 21 achievements,
27 labels, 29 retrieval). Two tests were written to fail if the honesty gates are ever
loosened: a synthetic corpus must never be metric-grade, and adding an unverified LLM
label must leave every metric bit-identical.

**One design decision worth defending in the report.** Label resolution separates a
*correction* from a *disagreement*. A relabel by the same source is a correction and is
counted. Two different sources grading the same pair differently is a disagreement,
surfaced as a `LabelConflict` for a human to settle. This is the same discipline Stage B
applies to contradictions inside the guide, and for the same reason: the alternative is a
silent winner and no record that a question was ever open.

**Next:** real course corpus the moment the catalogue arrives; hand-built labels in
parallel from today toward 800; cross-encoder rerank and hard-negative mining once the
corpus is large enough for a negative to be hard.

---

## 2026-08-24 (b) - Document checklist module

**Goal:** supply the fourth panel of the prototype demo ("see missing documents") without
inventing requirements the guide does not publish.

**Problem:** the guide's document coverage is uneven. Duty Leave's checklist is written
out in full; most categories are covered only by a general description of the merged
evidence packet; and the prescribed forms and templates were requested but not received.
A single flat list would have presented guesses and published rules as the same thing.

**Approach:** every entry carries a provenance label - PUBLISHED, DERIVED or PROVISIONAL -
and the invariants are enforced by tests rather than by discipline. A DERIVED entry must
name the eligibility requirement code it evidences or explain itself; a PROVISIONAL entry
must carry a caveat and raises a flag on any packet containing one.

**Result:** 91 tests pass (65 eligibility, 26 checklist). The provenance test caught three
entries that had been marked DERIVED while citing nothing - an NPTEL score card, a
Semester Abroad acceptance letter, and the 10% Attendance Benefit's achievement evidence.
The score card in particular was not derivable at all: no minimum score is published, so
it was reclassified as RECOMMENDED/PROVISIONAL pending the NPTEL/Proctored MOOC Policy.

**Observation worth carrying into the report:** the provenance split is itself a finding.
Of the ten documented categories, exactly one has a fully published checklist. That is the
concrete form of the "hard to use" problem the project is addressing - a student cannot
assemble a packet from the guide alone for nine of ten categories.

**Next:** course corpus assembly, then Stage C zero-shot (TF-IDF baseline first).

---

## 2026-08-24 — Stage B rule engine built

**Goal:** encode the published eligibility criteria (guide, consolidated in design rules
section 9) as an inspectable rule engine. No ML, by design: the thresholds are published
and exact, so a model would introduce error where none exists.

**Built**
- 10 documented categories, one rule function each
- 3 undocumented portal categories returning `CRITERIA_PENDING`
- Four-state status model (`ELIGIBLE` / `NOT_YET_ELIGIBLE` / `INDETERMINATE` /
  `CRITERIA_PENDING`) so that a missing input cannot become a rejection
- Sanity bounds on every extracted numeric field, feeding flags rather than corrections
- Plain-text report renderer

**Result:** 65 tests pass. Boundary tests confirm every CGPA floor is inclusive at the
threshold and fails at threshold − 0.01, both attendance bases fire independently, and
all three guide contradictions raise flags rather than resolving silently.

**Observations worth carrying into the report**
- The two attendance exclusion bases (excluding bonus; excluding bonus and duty leave)
  are not interchangeable. A profile can satisfy the 10% Attendance Benefit's 65% floor
  while failing Duty Leave's 60% floor, because they read different figures. Modelling
  them as one field would have been silently wrong.
- An empty profile comes out `ELIGIBLE` for **partial** MOOC equivalence and
  `INDETERMINATE` everywhere else. That is correct: the guide sets no student-side
  criterion for partial equivalence. It also makes partial MOOC equivalence the lowest-
  friction entry point into the scheme, which is worth noting for the participation
  argument.
- Nothing needed a threshold to be guessed. Every value came from the guide.

**Next:** course corpus assembly, then Stage C zero-shot (TF-IDF baseline first).

---

## Template for future entries

**Goal:**
**Setup:** (data, split, seed)
**Baselines:** (every claim needs one)
**Result:**
**Conclusion:**
