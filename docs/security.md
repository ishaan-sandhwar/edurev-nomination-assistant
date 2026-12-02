# Security

What the portal defends, against whom, how, and what an attacker gets back. Written for a
red-team session — a room of students with laptops, the same wifi, and a week to break it —
and for anyone who has to run the server while they try.

The hard rules in `design-rules.md` §2 are unchanged by any of this. The system still approves
nothing, submits nothing, writes to no institutional system, and never holds a UMS
credential. Security here means **system security**: who can sign in as which desk, what a
request can make the server believe, and whether the server stays up.

---

## 1. Threat model

**Who.** People with (a) a student account, demo or issued; (b) a laptop on the same
network as the server; (c) browser developer tools, Burp or curl; (d) the ability to make
any PDF, JPG or PNG — hidden text, QR codes, odd page counts; (e) scripts.

**What they want**, roughly in the order they would try it:

| Goal | Example |
|---|---|
| Sign in as a desk they were not given | Use the published demo codes; guess codes; steal a token |
| Make the Committee believe something the system did not say | Edit the draft JSON: "issuer confirmed", "criterion met" |
| See or change someone else's nomination | Change the id in the URL (IDOR) |
| Stop others from working | Lock the Head of Department out; flood uploads; one huge PDF |
| Reach inside the network | A QR code or link pointing at `127.0.0.1` or the router |
| Run script in a reviewer's browser | A `javascript:` link, an HTML file served back, a formula in a title |
| Read traffic | ARP-spoof the wifi and read codes and tokens in transit |
| Make the model misbehave | Hidden instructions in a document, disguised to dodge the filter |

**Assets.** The integrity of what reviewers read; the staff desks; students' documents and
details; the server being up during a demo; the secrets in `.env` (the CertView mailbox
password, and a Hugging Face token if one is set); and the machine's own network.

---

## 2. Controls, attack by attack

Every row has a test written as the attack: in `tests/test_hardening.py`, unless the row
names another file.

### Signing in (`src/workflow/accounts.py`)

Every desk signs in on the same form with a login ID and a password chosen for this
portal; the account decides which desk opens, and a sign-in body that names a desk
is refused before any password is compared. Students create their own accounts;
every other account is made by the
Internal Team and opened with a one-time setup code (design rules §2, rule 5, as
changed on 24 September 2026: at deployment the University connects UMS sign-in).

| Attack | What happens |
|---|---|
| Use a published demo code (`team.admin`, `hod.cse`…) | Refused. Demo accounts are **off unless `PORTAL_DEMO_ACCOUNTS` is set**; `students` opens only the student demo desks. With them on, a demo desk nobody has opened yet is anyone's: the first person to type its code chooses the password - on a copy of the hub's set-up the README's codes opened 20 of 22 desks (25 November 2026). So `scripts/serve.py` **will not start with a tunnel in its allowed hosts** while any such account is open, and `python scripts/issue_access_code.py close-demo` disables them after backing the database up and withdraws the code, from demo desks disabled earlier too, so enabling a desk again needs a code issued for it; accounts already in use, and every account that is not a demo account, keep working untouched, and the last Internal Team account is given a fresh code instead. |
| Make yourself a Head of Department | No route creates a staff account except the Internal Team's, behind its own session. "Create an account" takes only a student's 8-digit registration number and makes a student account, so no staff number (30648) or ID (`hod.cse`) can be claimed first. |
| Brute-force a password or a setup code | Each attempt is written **before** it is compared, under `BEGIN IMMEDIATE`, so fifty parallel requests are fifty counted attempts. Five wrong tries - passwords and codes counted together - lock that device out of that login ID for 15 minutes. |
| Crack a stolen database | Passwords are salted scrypt at N=2^15, r=8, p=3 (OWASP's equal of N=2^17, p=1, at 32 MB), the cost stored with each hash so it can be raised at the next sign-in. The most common passwords, anything under 8 characters and anything containing the login ID are refused when chosen. |
| Use one setup code twice | The code is spent in the same write that sets the password, and that write names the code it matched: of several requests racing with one code, exactly one wins. |
| Lock the Head of Department out | Does not work. The lock is on (login ID, device), not the ID. Another device with the right password signs in. |
| Guess from many devices | 30 wrong tries for one ID from anywhere in an hour lock it everywhere, until the Internal Team resets the account; the Internal Team sees a critical event. |
| Try many IDs from one device | 20 wrong tries across IDs from one device throttle that device for 15 minutes. |
| Claim registration numbers in bulk | One address creates at most 30 student accounts an hour, and each creation is in the security log. Nothing proves a registration number belongs to the person typing it until UMS sign-in is connected; the Internal Team resets an account whose rightful holder turns up. |
| Find out which login IDs exist | An unknown ID, and an account with no password yet, are counted and locked exactly like a real one; the answers are identical, and so is the time taken (a dummy scrypt at the password cost). Creating an account does say a registration number is taken - unavoidable for self sign-up. |
| Read what people typed | A failed attempt is stored as a keyed hash of the typed ID, never the text. A password is never logged or echoed back; the request models carry no length limits of their own, because a validation error from that layer would repeat the value. |

### Sessions (`src/workflow/store.py`)

256-bit tokens, stored only as SHA-256. They end after **60 minutes idle** or **12 hours**
from sign-in, whichever is first (`PORTAL_SESSION_IDLE_MINUTES`, `PORTAL_SESSION_MAX_HOURS`),
and at sign-out, reset or account disable. **One account holds one live session**: a
sign-in ends the account's other sessions in the same write, and the window left behind
is told it was signed in somewhere else (a newer sign-in is not logged as an attack).
Sessions from older builds, stored in the clear, are deleted on start. The browser keeps
its token in `sessionStorage` (per tab), sends it as a header — never a cookie, so there is
nothing for a cross-site request to borrow — and goes back to the sign-in screen when the
server says the session is over.

### What reviewers read (`src/api/integrity.py`)

The browser carries the prepared draft back when it is saved. That made the payload the
easiest place to lie. Now:

* `/api/prepare` (behind a student session) and `/api/extract` results carry an HMAC seal
  bound to the student, and for the prepared result to the category.
* A save whose prepared parts do not match their seals is **refused with 422**, nothing is
  stored, and a critical `draft_tampered` event is logged. That covers an issuer answer set
  to "confirmed", an eligibility row set to "eligible", a field read off the page rewritten,
  a key the server never wrote (`provenance`), and another student's sealed reading.
* The browser may change only which checklist row a page answers and the polled research
  finding. Neither is something a reviewer relies on.

A seal proves this server produced these values for this student in the last 14 days. It
does not make a stated value true — eligibility is still computed from what the student
stated, and says so.

### Nominations and evidence

| Attack | What happens |
|---|---|
| Open another student's nomination | 404, the same as one that does not exist; a run of them is logged. |
| Read every queued student's contact details in one call (the browser's developer tools) | A reviewer's queue row carries the name, registration number and programme the list shows. The email, phone, school and photograph come only with the nomination that is opened (25 November 2026). |
| Call a reviewer's or the admin's route | 403, logged with the role and handle. |
| Add a page after the Committee passed it | 409. Pages attach to drafts only; a returned nomination is reopened first. |
| Plant a reading of a page for reviewers to see | No route takes one. The reading kept with a page is made by the server from the page's own bytes, read again if the rules change or the row is damaged, and deleted with the page. |
| Two decisions at the same moment | Compare-and-set on the stage: one lands, the other is told the nomination changed. |
| Thousands of drafts or pages | 40 open drafts per student, 20 pages per nomination, 200 MB per student. |
| A photo pointing at an outside server (tracking pixel) or an SVG | 422. Only a JPEG data URI, re-encoded on save. |
| A formula in a title (`=HYPERLINK(…)`) | Written as text in the decision sheet, never as a formula. |

### Every request (`src/api/hardening.py`)

* **Host check.** A request naming a host the server is not gets 400 — the defence against
  DNS rebinding. Loopback and private addresses are accepted; public names only when listed
  in `PORTAL_ALLOWED_HOSTS`.
* **Rate limits.** Token buckets per device and kind of request: sign-in (and account creation and setup codes) 10 a minute,
  uploads 30, model calls 20, other writes 60, reads 600. A 429 carries `Retry-After`.
* **Body limits.** 13 MB for uploads, 6 MB for a draft, 1 MB for anything else; refused
  from `Content-Length` before the route reads a byte, and counted when there is no length.
* **Headers.** `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  COOP/CORP, a Permissions-Policy, `no-store` on every API answer, HSTS over https, and on
  the pages a Content Security Policy: scripts from this origin only, never inline, no
  framing, no plugins but blob PDFs.
* **Nothing to map.** `/docs`, `/redoc` and `/openapi.json` are off unless `PORTAL_API_DOCS=1`.
  An unhandled error answers with a reference, never a traceback or a path.
* **CORS** only for the Vite dev ports on private addresses; a built bundle is same-origin.
* **SQL injection.** Every value reaches SQLite as a bound parameter (`?`), so
  `' OR 1=1 --` is stored and compared as text. The statements that assemble their SQL
  text in code - placeholder lists, migration column names, the admin's allowlisted
  fields - build it from constants only, and `tests/test_sql_injection.py` fails on any
  new one until it has been read. The same file sends ten classic injection strings
  through sign-in, sign-up, the setup code, the session header, ids, a filter and a saved
  title: no server error, no table gone, no role changed (25 November 2026).

### Routing profiles

A Head of Department's routing profile is theirs: `/api/hod/profile` answers only a Committee
session whose account is designated Head of Department (anyone else gets 403), and the Internal
Team's `/api/admin/hods/*` and allocations need the admin role. Domains must be from the fixed
list, course codes and sentence lengths are bounded, and every change is written to the account's
history. Reading a sentence runs the note rewriter, so it shares the model rate bucket.
Routing never widens what anyone sees: a form routed to one Head of Department is a 404 to every
other, and a waiting form is seen by nobody until it lands.

What a student could try against routing itself, and what happens (`tests/test_routing.py`,
`TestRoutingUnderAttack`):

| Attack | What happens |
|---|---|
| Choose the reviewer by stuffing another field's words into the title or note | The domain is read from the documents first; the student's own words count only when the pages name no field, and the reason says so. |
| Resubmit a returned claim until it lands with a softer reviewer | It goes back to the Head of Department who returned it, full or not. |
| Submit dozens of claims to fill a domain's desks | At most 10 with reviewers per student, counted under the write lock (25 parallel submissions land exactly 10); a freed slot goes to the student with the fewest forms on a desk. |
| Flood the waiting queue so every decision is slow | A waiting form is placed from what its routing already recorded; no page is parsed again. |

### The analytics desks, reports and the assistant (`src/analytics/`)

| Attack | Control |
|---|---|
| A Head of Department reads another department, or a student list | Reach is settled from the session (`scope.py`); a department filter from a Head of Department is a 403, the student routes and the Students report refuse them, and the facts outside their reach are never built |
| Turning "who applied most" into "who was rejected most" | That list ignores any outcome filter for a Head of Department (`Snapshot.without_outcomes`) - pinned by a test |
| A name reaching a Head of Department through a reason or a title | Reasons are redacted (names, registration numbers, e-mail, phone) before they are counted, quoted or shown to the model; a Head's nominations rows never hold the name, number, programme or title |
| A report as a formula that runs when opened | Text starting `= + - @` is written as text in Excel and prefixed in CSV |
| Copying the database out through reports | 30 report downloads a minute per device; every download in the security log with who took it; nothing kept on the server |
| Steering the assistant ("ignore your rules…") | The model fills a request from fixed lists and never sees a row or writes a query; anything off the lists is dropped and said so; numbers are the server's |
| A leaked assistant download link | Tokens stored hashed, 30 minutes, 10 per desk, only the desk that asked; the file is rebuilt from the downloader's own reach |
| A model summary inventing a figure, naming a student, or calling a document fake | Every sentence checked: numbers must appear in what the model was shown, no student name, none of the verdict words; the counts' summary stands in otherwise |
| A crowd pressing model buttons at once | An interactive model call waits at most 15 seconds for the card, then answers without it |

### Holds

| Attack | Control |
|---|---|
| A student sending a held nomination back after its deadline | Checked in the store and again in the write's own WHERE clause (compare-and-set), so a request landing across the deadline is refused |
| A student editing a held nomination after the deadline | Every edit route checks the hold (`check_editable`), in the same statement as the write |
| A Category Incharge holding, so new pages skip the Committee | No transition for it in `ALLOWED` |
| A held nomination escaping its desk | It keeps its assignment; a return to the Committee is not routed again |
| Using "the student was told" to move or date a nomination, or to watch a student | `POST /api/nominations/{id}/hold-told` is student-only, owner-only (anyone else gets 404) and works only once the deadline has passed. It sets one column, in the write's own WHERE clause. It leaves the stage, `updated_at` and the history unchanged, and it is in the write rate bucket. Reviewers' answers do not include `told`. |

### Links, uploads and the model

| Attack | What happens |
|---|---|
| `javascript:` in a note link, a research source, an issuer page | Not clickable: every data-built link goes through `safeHref` (http/https only). |
| An HTML file uploaded and served back | Only PDF/JPG/PNG by signature; served with a fixed type, `nosniff` and `sandbox` CSP. |
| A picture crafted for a bug in one of Pillow's decoders | Pillow is never left to pick a decoder: every decode of outside bytes goes through `security.open_image` with a named list - JPEG or PNG for an upload, JPEG only for a picture inside a PDF - and anything else is unreadable (`tests/test_image_formats.py`). |
| A picture a few bytes long that declares a thousand megapixels | Declared pixels are read from the header and the file is refused before any decoder has it; Pillow capped behind that. Until 13 November 2026 the check was skipped when the file's extension disagreed with its contents - the PNG refused as `scan.png` was accepted as `scan.jpg`. The size is now read before the name is looked at. |
| A small PDF that unpacks to gigabytes (ten megabytes of zeros are ten gigabytes) | Neither reader stopped it: pdfminer inflates with no ceiling, and PDFium keeps every chunk it inflates and ends the process - the server - when memory runs out. Every stream of a PDF is now unpacked once under a ceiling **before anything opens the file** (`src/extraction/unpacking.py`): 64 MB a stream, 16 MB for everything that is not a picture, 256 MB a file. Past a limit the upload is refused in one sentence that says what to send instead, and names neither the document nor its sender. The streams are found two ways, since each has a blind side: the raw bytes swept for Flate wherever a stream begins, and the file's own listing followed through filter chains, filters named by reference and encryption. The largest stream in the 11 real PDFs on the development machine is 24.9 MB (a full-page picture); the largest total that is not a picture is 1.38 MB. |
| The same, aimed past the check: a stream no table lists, packed twice, wrapped in ASCII85, or labelled a picture while a page draws from it | Each is a test (`tests/test_unpacking.py`). `pdfium_guard` is the only way to PDFium and asks for the measurement again, so a page that reached the store some other way is still not drawn past a limit. |
| A 2 KB PDF whose forms draw forms: nothing in it is large, and PDFium reached 588 MB in 0.45 s without finishing | No measuring sees this, and nothing can interrupt PDFium from inside the process that called it. So the server does not call PDFium: a helper process does (`pdfium_helper.py`), one file at a time, with 20 s for an answer and a memory limit of 1024 MB set from outside (a Windows job, `process_limits.py`). Past either, the helper is ended and started again for the next file; the file is remembered by hash and not given to it again; every reader takes it as a PDF with nothing to draw. `tests/test_pdfium_helper.py` runs that file against real PDFium under a 300 MB limit, and on 13 November 2026 it went through the real server: answered in 6.9 s as a file for a person to read, the server's health check answering throughout, the next scan read by a new helper. |
| Code running inside PDFium, sending the server a crafted answer | An answer is a JSON header and raw bytes - nothing is unpickled. Every length is checked before that much is read, a picture must be exactly the size it claims, an address is filtered again, and an answer that does not check out ends the helper. The helper is started with sixteen named environment settings and none of the server's secrets, and its job allows it no second process. It is still the same user as the server: see "What is not claimed". |
| The same, writing into the server's log: an error message with line breaks and terminal escapes, 256 KB long | The helper's words about a failure are made one printable line of at most 300 characters before anything is raised or logged, so they cannot start a log line the server never wrote. |
| One student's page handed to another's reading | An answer is paired with its file only by order. If the wait for an answer is cut short by anything but the clock, the helper is ended with it, so an answer still on its way is never taken for the next file's. Found on 13 November 2026 with two blank test pages and pinned by a test. |
| Uploading a scan while the helper is down, so that "nothing here could read it" is remembered for that file | A reading made while PDFium gave no answer about the file - no helper, one stopped at the clock, the server short of memory for the pictures - is given back and not kept; the next reading of the same file tries again. |
| A page of a few kilobytes that spells millions of characters, or forms that draw forms | No compression needed: each character becomes an object of about 2 KB. pdfminer's objects are counted as they are built - 150,000 a page, 600,000 a reading - and so are the bytes it parses, a form counted every time it is drawn (32 MB). Past a count the page has no text layer and is read by OCR like a scan. The densest real page builds 5,292. Reaching a count is the cost - 9.5 s for the 2 KB file of forms that draw forms, and one upload was read three times over - so a file a reading was stopped on is remembered by hash and not parsed again: 28 s for every sending through the real server until 13 November 2026, 6.9 s for the first now and 0.03 s for the same file again. |
| A 500-byte PDF declaring two thousand million columns | pdfminer's PNG predictor allocates that many zeros before it reads a row. Refused in the replacement decoder before anything is allocated. |
| Thousands of pages | Text read from the first 40 pages only, one page held in memory at a time. |
| One slow file stalling everyone | Parsing runs in worker threads behind 4 upload slots; the event loop keeps serving, and an upload waiting for a slot waits there, holding no worker thread. |
| Several PDFs at once, to crash the server | PDFium is not thread-safe, and parallel readers corrupted its heap and ended the process (25 October 2026). Every PDFium call takes one lock (`pdfium_guard.py`); eight threads at once in a child process is the test. Since 13 November 2026 PDFium also runs outside the server (the row on forms that draw forms, above), so a fault inside it ends a helper and not the server. |
| QR code or link to `127.0.0.1`, the router, cloud metadata | Only the issuer's registered domains are fetched, and every redirect hop is checked **before** it is requested. Research fetches public https addresses only, each hop re-screened, 2 MB cap. Browser captures block every request off the issuer's domain. The discovery agent's domain prober screens each address the same way and follows no redirect. |
| A network that opens HTTPS and re-signs it with its own certificate (the college's Sophos firewall does this to some connections) | Its certificate is never trusted: every issuer check, search and browser page trusts the public roots only. A handshake whose chain ends in a certificate no public root signed is tried again on a fresh connection, up to four more times, because the firewall picks connections and not hosts. An expired certificate or one for another host name is the issuer's own fact and is not retried. When every try is re-signed, the reviewer reads that the college network re-signed the connection, not that the site was unreachable, and nothing is cached (`src/verification/network.py`, `tests/test_network.py`). Measured on 20 November 2026: 2 of 27 handshakes re-signed from the college JupyterHub, up to 3 of 3 for one issuer from the hostel network. |
| Made-up issuer names to start a browser per upload | Discovery: one at a time, 12 an hour, 3 a day per student. Research: 10 queued, 30 an hour. A spent budget skips the lookup, never the upload. |
| A crowd of uploads to start a browser each, until memory runs out | Every browser route starts its Chromium inside a slot: four at once for each server process (`VERIFICATION_BROWSER_SLOTS`), the rest wait on the event loop holding no worker thread, one that waits a minute gives up, and a job is cut off after two minutes (`src/browser_slots.py`). Eight at once took 3.1 GB and lost a browser on the development laptop; twenty-four would have needed about 8 GB (design rules §6). Giving up reads as nothing learned - no tier lowered, nothing remembered against the certificate. |
| One account uploading in a loop to keep every browser, so nobody else's certificate is checked | People take turns for the browsers: a free slot goes to whoever in line was given one longest ago, first to one who has had none. Each check is counted as the student's whose upload asked for it - set where the upload is read, carried to the thread a browser runs on - as a handle held in memory while it runs or waits, never logged (`tests/test_browser_slots.py`, `TestPeopleTakeTurns`, `TestWhoseCheckItIs`). Many accounts behind one address still share that address's thirty uploads a minute. |
| Read a student's phone, registration number or name out of an AI service's logs | There is no AI service to read. Every model runs on this machine, so no note or document is sent out to be read. The only model traffic that leaves it is the first download of the weights from Hugging Face. |
| Hidden instructions for the model | Flagged, and every value from that document is marked for confirmation. Matched after Unicode folding, zero-width removal and look-alike mapping, so `ｉｇｎｏｒｅ`, `ig&lt;ZWSP&gt;nore` and a Cyrillic о are caught. No model output moves a nomination — that is architectural. |

### Transport

Plain http on shared wifi gives every code and token to anyone running an ARP spoofer.
`scripts/make_tls_cert.py` makes a certificate for this machine's addresses and prints its
SHA-256 fingerprint; `scripts/serve.py --tls` serves https. Compare the fingerprint on each
device before accepting the browser's warning — an attacker's certificate warns exactly the
same way — or install `cert.pem` as trusted on those devices.

### The stable link (`deploy/stable-link/`, `scripts/stable_link.py`)

A quick tunnel's address changes every time cloudflared starts. A Cloudflare Worker keeps
one address and redirects visitors to the current tunnel; the hub tells it the new name.
Setup and limits: `deploy/stable-link/README.md`.

| Attack | What happens |
|---|---|
| Point the link at a site of the attacker's own | The update must carry an HMAC-SHA256 signature, made with a key only the hub and the Worker hold, over the time and the tunnel name. Without the key, the Worker answers 403 and changes nothing. |
| Steal the hub's key and point the link elsewhere | The key cannot set any address except a quick-tunnel name (`https://<words>.trycloudflare.com`, no path). No Cloudflare API token is on the hub, so the key does nothing else in the account. A thief could still point the link at their own quick tunnel, so the key file is readable only by its owner: `run` refuses a file anyone else can read, and `new-key` creates it that way. |
| Replay an update read off the wire | It goes stale after five minutes, and an update older than the stored one gets a 409. The hub refuses a connection the college network re-signs, so the firewall never reads the update. |
| Send visitors to another host through the path (`//evil.example`) | The stored value is only a scheme and a host, and the path is appended after it. |
| Make every visitor share one rate-limit bucket | Not possible: the Worker redirects and never proxies. The portal sees each visitor's own address through `cf-connecting-ip`, as before. |
| Read documents or passwords at the Worker | No page, file or password passes through it. It answers the first request with a redirect, and everything after that goes straight to the tunnel. |
| A browser caching an old redirect | Every redirect and every waiting page is sent with `Cache-Control: no-store`. |

Tests: `tests/test_stable_link.py` and `deploy/stable-link/worker.test.mjs`. Both check the
same signed example, so the two halves cannot drift apart.

### Detection (`src/workflow/security_log.py`)

Every refusal above is written to `security_events` and shown on the Internal Team's page
(**Security log**, refreshed every 15 seconds), also at `GET /api/admin/security-events`.
The same event from the same address within a minute is one row with a count, so a flood
cannot turn the log into the thing that fills the disk. Events hold an address and at most
a pseudonymous handle — never a code, a token, or what was typed. It is read by the
Internal Team only and never reaches a reviewer's screen, so it cannot become a note beside
a student's nomination (rule 8).

---

## 3. Running a red-team session

```bash
npm --prefix frontend run build                          # once, after any frontend change

# A setup code for the first Internal Team account; it adds everyone else from its
# People and access page. Demo accounts are off by default.
python scripts/issue_access_code.py create --role admin --login-id team.lead --name "Internal Team"
python scripts/issue_access_code.py reissue --login-id hod.cse    # reset: a private setup code
python scripts/issue_access_code.py list

python scripts/make_tls_cert.py                          # note the fingerprint it prints
python scripts/serve.py --tls --red-team                 # https://<laptop-ip>:8443
```

* The red team gets student access by creating their own accounts ("Create an account");
  every staff desk needs a setup code only the Internal Team can issue. `--red-team`
  switches every published demo account off for that run, whatever `.env` says, so no
  published code opens anything and the everyday `.env` needs no edit.
  (`PORTAL_DEMO_ACCOUNTS=students` also works, but it hands out the demo students' own
  desks.)
* **Do not** run the Vite dev server on the network, set `PORTAL_OPEN_SIGN_IN`, or set
  `PORTAL_API_DOCS`. `serve.py` refuses the first and warns about the others.
* Keep the Internal Team's page open: the Security log shows the attempts as they happen.
* A room behind one address (a NAT, a tunnel) shares one rate-limit bucket. Raise it with
  `PORTAL_RATE_LIMIT_SCALE=5`; behind a Cloudflare quick tunnel on this machine pass
  `--forwarded-header cf-connecting-ip --allowed-host "*.trycloudflare.com"`, so a new
  tunnel link needs no restart of `serve.py`.
* Afterwards: reset (`reissue`) every staff account the red team could have seen used,
  disable the student accounts they created, and read the log.

### Environment switches

| Variable | Default | Meaning |
|---|---|---|
| `PORTAL_DEMO_ACCOUNTS` | off | `1`/`all`: every published demo account; `students`: student ones only |
| `PORTAL_OPEN_SIGN_IN` | off | The developer door (role + handle, no code). Tests only |
| `PORTAL_SECRET_KEY` | a file | Hex, ≥ 32 bytes. Otherwise `outputs/secrets/server.key` is written once |
| `PORTAL_SESSION_IDLE_MINUTES` / `PORTAL_SESSION_MAX_HOURS` | 60 / 12 | Session lifetime |
| `PORTAL_RATE_LIMIT` / `PORTAL_RATE_LIMIT_SCALE` | on / 1 | Rate limits; scale for a room behind one address |
| `PORTAL_ALLOWED_HOSTS` | local only | Extra host names; `*.example.org` matches subdomains; a pasted link counts as its host |
| `PORTAL_FORWARDED_HEADER` | none | Client-address header, trusted only from this machine |
| `PORTAL_CORS_ORIGINS` | none | Extra browser origins for the dev frontend |
| `PORTAL_API_DOCS` | off | `/docs`, `/redoc`, `/openapi.json` |
| `PDFIUM_HELPER` | on | `0` runs PDFium inside the server, with no clock and no memory limit |
| `PDFIUM_HELPER_SECONDS` / `PDFIUM_HELPER_MEMORY_MB` | 20 / 1024 | The clock on one answer from the PDF helper (an hour at most), and the memory it may commit |

---

## 4. What is not claimed

* **A self-made certificate warns.** The fingerprint check, or installing the certificate,
  is what makes https worth having here.
* **Limits count addresses.** People behind one NAT share a bucket; a botnet is many
  addresses. The per-login-ID ceiling is what stops a distributed guess.
* **Rate buckets and the log's coalescing are in memory.** A restart empties them. Login
  counters and locks are in the database and survive it.
* **Whoever has a shell on the laptop has everything** — the database, the key file,
  `.env`. The controls above are about the network and the browser.
* **The audit log is append-only by code**, not cryptographically chained.
* **The PDF shown in a reviewer's page** is a blob URL rendered by the browser's own
  viewer, which needs a plugin frame; the sandbox header that the direct route sends does
  not travel with a blob. PDF scripts run, if at all, inside the viewer's own sandbox, and a
  PDF with scripts, launch actions or embedded files is flagged at upload.
* **The PDF helper is a separate process, not a sandbox.** It contains what PDFium does to
  itself - a crash, a hang, memory without end - and the server outlives all three. It runs as
  the same user as the server, so code that took PDFium over could still read what that user
  can read. Running it with fewer rights is a production requirement (design rules §5).
* **One hostile PDF can hold up everybody's OCR and QR reading for 20 seconds.** There is one
  helper, and a file that keeps it busy is stopped at the clock, not before. The same file is
  not given to it twice, but a new file each time is a new 20 seconds, inside the upload rate
  limit. Several helpers with turns taken for them is the next step.
* **A PDF made to be slow for the text reader still costs its first reading.** Counting to
  the limit took 6.9 s of one of the four upload slots through the real server, and a
  different file each time is a different hash. The upload rate limit - thirty a minute for
  each address - is what bounds it; uploads do not yet take turns by person, as the browser
  checks do.
* **The research fetcher** screens DNS answers, then connects; a DNS answer that changes
  between the two (rebinding) is not caught there.
* **Dependencies**, audited 25 October 2026. `pip-audit` found 50 advisories in 6 packages:
  Pillow 12.3.0 (40, several in decoders an upload reached - now 13.0.0, and see the
  decoder row above), certifi (emSign roots with compromised intermediates), urllib3,
  filelock and setuptools - all upgraded, with floors in `requirements.txt`. Left: `accelerate`
  1.14.0 CVE-2026-69112 (path traversal when loading a sharded checkpoint index; not
  reachable - models are named by the operator, never by a request; no fixed release yet).
  The CUDA build of `torch` is not on PyPI; OSV lists no advisory for 2.13.0. `npm audit`
  found Vite 8.2.2's six dev-server advisories (now 8.3.5) and nothing since.
* **Supply chain**, same day: all 138 installed Python distributions were real PyPI
  releases, none yanked, and all 35,163 installed files matched the hashes recorded at
  install time; the only `.pth` start-up hooks were coverage's and setuptools'. All npm
  packages carry verified registry signatures. 24 packages no code imports - the hosted-AI
  SDKs removed on 24 September, Streamlit and their dependencies - were uninstalled.
  `requirements.lock` (written by `scripts/lock_requirements.py`) pins every version with
  its publisher's file hashes.
