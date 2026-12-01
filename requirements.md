# Requirements — Nestmed Coding Workflow (MVP)

Back to [README](README.md) · [ARCHITECTURE](ARCHITECTURE.md) · [DATA_MODEL](DATA_MODEL.md) · [requirements](requirements.md) · [plan](plan.md) · [WRITEUP](WRITEUP.md) · [DEMO](DEMO.md)

Source of truth for what we are building. Everything here was agreed in discussion. Items still tagged were proposed by Claude and accepted
without specific discussion ("ok on the rest"); they can be changed cheaply. Decisions log: §17.
Plan and task breakdown live in `plan.md`; tasks reference the IDs below (e.g. `R-STEP2-03`).

---

## 1. Context

| Item | Detail |
|---|---|
| Who | Nestmed sells AI-assisted medical coding to home health agencies. |
| Requirements source | `Nestmed_Services_Overview.pptx` (the customer deck), esp. slide 8 (10-step workflow), slides 3–7, 9, 11, 14. Sample pain points from `handout-coding-tracker.xlsx`. |
| Assignment | Originally a 20-min live build; now a **take-home**, demoed **tomorrow (2026-12-01)**. |
| Quality bar | Polished, professional demo that mirrors **~80% of a finished product**. |
| Audience / testers | 5 people: **Mo, Kit, Barak, Osama, DS** (DS = the candidate). Each must be able to try it independently, from a hosted link. |
| Data | **Fake data only.** No real patient data (PHI) anywhere. |

## 2. Glossary

| Term | Meaning |
|---|---|
| Agency | The home health agency (the customer). Uploads physician notes, manages nurses, answers holds. |
| Nurse | Agency-employed clinician who visits the patient. Always called "nurse" (not clinician). |
| Physician note | Physician's documentation incl. Face-to-Face (F2F) encounter, diagnoses, home-care recommendation. Uploaded by the agency. |
| F2F | Face-to-Face encounter documentation required by Medicare to certify home health. |
| SOC / ROC / Recert / SCIC | Visit types: Start of Care / Resumption of Care / Recertification / Significant Change in Condition. |
| Coder (reviewer) | Nestmed certified coder. Reviews AI codes (Step 4), re-codes (Step 7). |
| QA (auditor) | Nestmed quality auditor. Audits and scores (Step 8). |
| Manager | Nestmed internal, read-only view across all agencies. |
| Hold | Chart paused because documentation is missing/unclear; sent to the agency. Pauses the TAT clock. |
| TAT | Turnaround time. Target 48 business hours. |
| Primary / secondary dx | Main diagnosis for home care / other active diagnoses (comorbidities). |
| Sequencing | Order of codes. Position 1 = primary. |
| Hard stop / Warning / Pass | Three check outcomes (deck slide 4). Hard stop blocks; warning informs; pass is OK. |
| Sandbox | A tester's private copy of the data = one agency. |
| Chart | One visit and everything attached to it (documents, checks, codes, holds, QA, history). Used interchangeably with "visit". |

## 3. Scope

### 3.1 In scope — the full 10-step workflow (deck slide 8), with Step 1 adapted

| Step | Deck name | What we build |
|---|---|---|
| 1 | Visit created | Agency creates the visit + uploads physician note; nurse notes entered **directly into Nestmed** (under the Agency role). Submitting nurse notes = visit complete. |
| 2 | AI validates F2F | AI extracts facts from the physician note; rules decide pass / warning / hard stop. |
| 3 | AI codes chart | AI (Claude) suggests ICD-10 codes with evidence; rules check them. |
| 4 | Coder reviews | Coder edits, reorders, approves or holds. |
| 5 | Hold for missing docs | Hold (auto from Step 2 or manual from coder) sent to agency; clock pauses. |
| 6 | AI watches | Triggered **by the agency's upload** (no background watcher). AI re-runs Steps 2–3. |
| 7 | Coder updates | Coder re-codes and sends to QA. |
| 8 | QA audits | QA reviews 100% of charts, fixes codes, scores, gives feedback. |
| 9 | Codes to EMR | **Automatic, simulated** write-back with export; failure + retry handled. |
| 10 | Green light | Chart = "Ready to bill"; dashboard reflects it. |

### 3.2 Out of scope (cut — and why)

| Cut | Why |
|---|---|
| Background watcher / QHIN document fetching (slide 6) | Upload-triggered re-check covers the demo; watcher needs integrations. |
| Real EMR integration | No EMR access (slide 10 says reviewers never access EMR); simulated. |
| Claim submission / billing | Agency's job, not Nestmed's. We stop at "Ready to bill". |
| OASIS review, POC review (slides 15–16) | Separate services; coding only. |
| PDGM grouping / payment calc, multiple payers | Medicare only; all primaries assumed Medicare-acceptable except the unpayable-primary list (R-STEP3-09). |
| Real-time agency-side hold workflows beyond upload+note | Agreed: agency resolves by uploading/annotating. |
| Emails / SMS / notifications | Everything surfaces in in-app queues. |
| User creation page, password reset, SSO | 5 fixed accounts. |
| S3 / object storage | Files stored in Postgres (Neon). Easy switch later. |
| QA ramp-up phases (100→10%) (slide 11) | 100% QA fixed for MVP. |
| Holidays in TAT; "counted from next business day" nuance (slide 9) | Weekends excluded only. |
| Business metrics (case-mix, functional status) (slide 7) | Process metrics only. |
| Onset/exacerbation dates (slide 14) | Not required by CMS (slide 14). Symptom control ratings are **built last** (R-STEP3-15). |
| Mobile layout | Desktop browser (Chrome) only. |
| Security protocols (deck slide 10: privacy-first handling, SOC-2 vendors, least-privilege PHI access) | **Skipped for MVP per interviewer.** We still use fake data only, hashed passwords, secrets in env vars, and per-agency data isolation. |
| Intelligent rules auto-suggestion (slide 5) | Fixed rule set. |

---

## 4. Users, roles, accounts

### 4.1 Accounts
- **R-AUTH-01** Exactly 5 login accounts for people: Mo, Kit, Barak, Osama, DS (plus the hidden automated-test account `e2e@nestmed.demo`, created only when PASSWORD_E2E is set; not shown on the login page or in the Manager view). Email + password. Emails: `mo@nestmed.demo`, `kit@nestmed.demo`, `barak@nestmed.demo`, `osama@nestmed.demo`, `ds@nestmed.demo`.
- **R-AUTH-02** Passwords set by us (Claude) and given to the user to share. Passwords are **never committed to git**; provided via environment variables on Render / `.env` locally.
- **R-AUTH-03** Passwords stored hashed (bcrypt or argon2). Never stored or logged in plain text.
- **R-AUTH-04** Login page with email + password; error message on wrong credentials (does not reveal which field was wrong).
- **R-AUTH-05** Session via signed, HTTP-only cookie (`Secure` in production). Expiry 12 hours. Logout button.
- **R-AUTH-06** Every page except login requires a valid session; unauthenticated → redirect to login.
- **R-AUTH-07** Multiple people may be logged in simultaneously, including on the same account.
- **R-AUTH-08** No user creation page, no password reset, no SSO.

### 4.2 Sandboxes (private copies)
- **R-TEN-01** Each of the 5 users owns **one private sandbox = one agency** (e.g. "Mo's Agency").
- **R-TEN-02** Every record (patients, visits, documents, holds, codes, QA, events) carries an `agency_id`. All reads/writes are scoped to the user's agency — **a user can never see or change another user's data** except via the read-only Manager view.
- **R-TEN-03** Data model supports adding more agencies (and more users per agency) later without schema change.
- **R-TEN-04** Each sandbox is seeded with the 4 demo visits (§16.1) on first start.

### 4.3 Roles — "Viewing as" switcher
- **R-ROLE-01** One login; a **"Viewing as"** switcher in the header with: **Agency / Coder / QA / Manager**.
- **R-ROLE-02** Current role is stored in the session and shown clearly in the header (role badge + agency name).
- **R-ROLE-03** History entries record both the **user** and the **role** they acted as (e.g. "Mo (Coder)").
- **R-ROLE-07** After login the role defaults to **Agency**; the last-used role is remembered for the session.
- **R-ROLE-04** There is **no nurse login**; nurse notes are entered under the Agency role (nurse is agency-managed). The form captures the nurse's name.

| Role | Can do | Sees |
|---|---|---|
| **Agency** | Create patient + visit; upload physician note; enter & submit nurse notes; respond to holds (upload doc / note); view own dashboard | Own agency's visits & statuses, holds addressed to them, final codes once Ready to bill. **Not** QA per-code verdicts or coder feedback (internal). |
| **Coder** | Review AI codes, edit/add/remove/reorder, approve, place hold, re-code | Coder queue (new + re-code), full chart, QA feedback on their charts |
| **QA** | Audit, mark codes correct/wrong, fix codes, add missed codes, score, feedback | QA queue, full chart incl. AI vs coder codes |
| **Manager** | **Read-only.** No actions on any chart. | All 5 agencies' charts + dashboard, filter by agency, drill into any chart read-only |

- **R-ROLE-05** Reset button (§16.2) available to the user for **their own sandbox only**, from any role except Manager. Manager view has no reset.
- **R-ROLE-06** Server enforces permissions (not just hidden buttons). A disallowed action returns an error and is not applied.

---

## 5. Chart statuses (state machine)

- **R-STATE-01** Fixed list of statuses (no free-text statuses):

| Status | Meaning | Clock |
|---|---|---|
| `AWAITING_NURSE_NOTES` | Visit created by agency; nurse notes not yet submitted | Not started |
| `PROCESSING` | AI running Steps 2–3 (initial or after hold resolution) | Running |
| `ON_HOLD` | Hold sent to agency, waiting on them | **Paused** |
| `CODER_REVIEW` | Step 4 (new) or Step 7 (re-code, flagged "Re-code") | Running |
| `QA_REVIEW` | Step 8 | Running |
| `WRITING_TO_EMR` | Step 9 in progress | Running |
| `EMR_WRITE_FAILED` | Step 9 failed; retry available | Running |
| `READY_TO_BILL` | Step 10, green light | **Stopped** |

- **R-STATE-02** Allowed transitions only:
  - `AWAITING_NURSE_NOTES → PROCESSING` (nurse notes submitted)
  - `PROCESSING → ON_HOLD` (Step 2 hard stop)
  - `PROCESSING → CODER_REVIEW` (pass/warnings, or AI failed → flagged for manual)
  - `CODER_REVIEW → ON_HOLD` (coder places hold)
  - `CODER_REVIEW → QA_REVIEW` (coder approves)
  - `ON_HOLD → PROCESSING` (agency resolves hold)
  - `QA_REVIEW → WRITING_TO_EMR` (QA submits)
  - `WRITING_TO_EMR → READY_TO_BILL` | `EMR_WRITE_FAILED`
  - `EMR_WRITE_FAILED → WRITING_TO_EMR` (retry)
- **R-STATE-03** Any other transition is rejected server-side.
- **R-STATE-04** Concurrency: two tabs acting on the same chart — the second action is rejected if the chart's status changed since the page loaded (optimistic check via version number). User sees "This chart changed — refresh".
- **R-STATE-05** A chart has at most **one open hold** at a time.
- **R-STATE-06** Re-code flag: a chart returning to `CODER_REVIEW` after a hold shows a **"Re-code"** badge (Step 7).

---

## 6. Step 1 — Visit created / nurse notes

- **R-STEP1-01** Agency can create a visit: patient (name, DOB, Medicare/MRN id — fake), **visit type** (SOC / ROC / Recert / SCIC), **SOC date**, physician name, assigned nurse name.
- **R-STEP1-02** Agency uploads the **physician note** at creation or later: **PDF upload or pasted text** (both supported). Max file size 10 MB; PDF only for files. Multiple physician documents allowed (e.g. referral + F2F).
- **R-STEP1-09** Agency can add physician documents only **before** nurse notes are submitted or **through a hold response**. No ad-hoc uploads while a chart is with Nestmed (keeps the AI result and the documents in sync).
- **R-STEP1-10** New visit form lets the agency pick an **existing patient** or create a new one. Nurse visit date defaults to the SOC date.
- **R-STEP1-03** Physician note is **optional at creation**; if absent when nurse notes are submitted, Step 2 raises hard stop "Physician note missing".
- **R-STEP1-04** Nurse notes: **free text** (no structured fields), plus nurse name and visit date. Required, min 20 characters; the Submit button stays disabled until valid.
- **R-STEP1-05** "Save draft" for nurse notes before submitting (confirmed). Drafts do not start the clock.
- **R-STEP1-06** Submitting nurse notes: locks them (read-only thereafter), **starts the TAT clock**, moves chart to `PROCESSING`, triggers Steps 2–3 automatically.
- **R-STEP1-07** After submit, nurse notes cannot be edited. Corrections/additions only come in through a hold response (as an addendum document).
- **R-STEP1-08** Duplicate prevention: cannot create a second visit with the same patient + visit type + SOC date in the same agency (spreadsheet had duplicate rows). Shows "This visit already exists" with a link.

## 7. Step 2 — AI validates F2F

- **R-STEP2-01** AI (Claude) **extracts** facts from the physician document(s); **deterministic rules decide** the outcome. The AI never decides pass/fail itself.
- **R-STEP2-02** Extracted fields: signed (Y/N), signature date, F2F encounter date, practitioner name, primary diagnosis (text), secondary diagnoses (list), home-based care recommended (Y/N), homebound statement (text, informational) — each with a supporting quote and document reference.
- **R-STEP2-03** Checks and outcomes:

| # | Check | Outcome if it fails |
|---|---|---|
| C1 | Physician note present | **Hard stop** — "Physician note missing" |
| C2 | Physician note readable (AI could read it) | **Hard stop** — "Document unreadable" |
| C3 | Primary diagnosis present | **Hard stop** |
| C4 | Home-based care recommended | **Hard stop** |
| C5 | F2F signed and dated | **Hard stop** |
| C6 | F2F date within 90 days before or 30 days after SOC date | **Hard stop** (SOC visits only — see R-STEP2-07) |
| C7 | Secondary diagnoses present | **Warning** |

- **R-STEP2-04** Any hard stop → chart goes **straight to `ON_HOLD`**, hold auto-created (source: AI) listing **every** failed check as an item, **sent to the agency** immediately. No coder confirmation.
- **R-STEP2-05** Warnings only → chart continues to Step 3. Warnings shown at the top of the chart for the coder; coder may proceed or hold; warnings stay in history.
- **R-STEP2-06** AI failure (API error/timeout/invalid output) → retry once automatically → if still failing, chart goes to `CODER_REVIEW` flagged **"Check F2F manually"**, with the raw documents shown.
- **R-STEP2-07** F2F date-window check (C6) applies to **SOC** visits only (F2F certifies the start of care). C1–C5, C7 apply to all visit types.
- **R-STEP2-08** PDGM check: **none**. All primaries assumed Medicare-acceptable at Step 2 (unpayable-primary check lives in Step 3, R-STEP3-09).
- **R-STEP2-09** Each check result displays: name, outcome icon (✅ / ⚠️ / ⛔), one-line explanation, and the quote it was based on.

## 8. Step 3 — AI codes the chart

- **R-STEP3-01** Claude suggests ICD-10-CM codes, ordered (position 1 = primary), each with: code, description, and **evidence** (document + exact quote; nurse-note quotes as supporting evidence).
- **R-STEP3-02** Only **physician-confirmed** diagnoses are coded (deck slide 14).
- **R-STEP3-03** Condition mentioned **only by the nurse** → **not coded**; shown in a **"Needs physician confirmation"** box with the nurse's exact words. Coder ignores it or places a hold (reason: Physician confirmation needed).
- **R-STEP3-04** Condition mentioned **only by the physician** (no nurse evidence) → **coded normally**, with an info note "No nurse evidence" (informational, not a warning).
- **R-STEP3-05** Code existence check against the bundled ICD-10-CM code list. AI-returned code not in the list → **dropped and flagged** ("AI suggested X — not a valid code").
- **R-STEP3-06** Descriptions shown are from the official code list, not the AI's wording.
- **R-STEP3-07** **Laterality** warning: code is an "unspecified side" code while the notes state a side (e.g. notes say "right knee", code M17.10 instead of M17.11).
- **R-STEP3-08** **Combination code** warnings (curated rules), e.g.:
  - Hypertension + heart failure coded separately → should be **I11.0**
  - Hypertension + chronic kidney disease → **I12.x**
  - Hypertension + heart failure + CKD → **I13.x**
  - Diabetes + CKD sequencing (spreadsheet "dm/ckd sequencing" pain point) → warn if E11.22 missing when both present.
- **R-STEP3-09** **Unpayable primary**: primary code not acceptable as a Medicare home-health primary per the **full official CMS PDGM clinical-groupings file** (e.g. symptom R-codes, certain Z-codes, manifestation codes) → **hard stop for the coder** (approve blocked until changed). Secondary positions are fine.
- **R-STEP3-10** **Excludes1** conflicts → warning, using the **full Excludes1 notes parsed from the official FY2027 tabular XML**.
- **R-STEP3-11** AI failure → retry once → chart to `CODER_REVIEW` flagged **"Code manually"** with an empty code list.
- **R-STEP3-12** Max 25 codes per chart (1 primary + 24 secondary).
- **R-STEP3-13** The AI suggestion is stored as an immutable version (`source = AI`) for later comparison (R-QA-03, R-QA-11).
- **R-STEP3-14** No onset/exacerbation dates are assigned (slide 14).
- **R-STEP3-15** **Symptom control rating** (0–4) per code, **deduced by AI from the nurse notes** with a supporting quote; coder and QA can change it. **Built last**, after everything else is complete.

## 9. Step 4 / 7 — Coder reviews / re-codes

- **R-CODER-01** Coder queue: charts in `CODER_REVIEW`, sorted by TAT due time (most urgent first); shows patient, visit type, status badges (New / Re-code / Check manually / Code manually), time left.
- **R-CODER-02** Chart screen shows: physician document(s) (PDF viewable inline or text), nurse notes, Step 2 results, warnings, "Needs physician confirmation" box, code list with evidence, history timeline, TAT clock.
- **R-CODER-03** Coder can: **edit** a code (type code → description auto-fills from code list; invalid code rejected), **add**, **remove**, **reorder by drag** (top = primary). Evidence for coder-added codes is optional free text.
- **R-CODER-04** Rule checks (R-STEP3-05/07/08/09/10) **re-run live** on every edit.
- **R-CODER-05** "Save" persists the coder's working list without changing status.
- **R-CODER-06** **Approve** → `QA_REVIEW`. Blocked (button disabled + reason shown) when: no codes; primary is unpayable; any invalid code. Warnings do **not** block.
- **R-CODER-07** **Place hold** (§10) available from coder review.
- **R-CODER-08** Re-code (Step 7): after hold resolution, the AI re-runs on all documents; coder's working list = **new AI suggestion**; the coder's previous list is shown alongside for reference.
- **R-CODER-09** Claim button: **dropped** — one person per sandbox makes it moot; concurrency handled by R-STATE-04. See §17.
- **R-CODER-10** Coder sees QA feedback on charts they coded once QA completes.
- **R-CODER-11** **Code search**: one box searching all FY2027 codes by code ("I50") or words ("heart failure"); shows official descriptions; only valid billable codes selectable. When editing position 1, codes not acceptable as primary are greyed out with "not allowed as primary".
- **R-CODER-12** When the primary is blocked (R-STEP3-09), the message lists other codes already on the chart that **are** acceptable as primary, each with a one-click **"Make primary"**. The AI is not asked to re-suggest.
- **R-CODER-13** Same search and "Make primary" tools available to QA.

## 10. Step 5 / 6 — Holds

### 10.1 Creating a hold
- **R-HOLD-01** Sources: **AI** (Step 2 hard stop, automatic) or **Coder** (manual).
- **R-HOLD-02** A hold contains one or more **items**; each item = reason (from fixed list) + free-text note saying exactly what's needed.
- **R-HOLD-03** Fixed reason list:
  - Physician note missing
  - Document unreadable
  - Primary diagnosis missing
  - Home-based care not recommended
  - F2F not signed / not dated
  - F2F date outside allowed window
  - Nurse documentation incomplete (e.g. wound measurements)
  - Physician confirmation needed (nurse-only condition)
  - Diagnosis clarification (e.g. historical vs active)
  - Other
- **R-HOLD-04** "Send hold" disabled until every item has a reason **and a note** (note required on every item). Items may optionally reference a specific diagnosis/code. For AI auto-holds, the AI writes each note (e.g. exact dates that failed). A hold is **per visit**, never per code.
- **R-HOLD-05** Sending: status → `ON_HOLD`, **clock pauses**, hold appears in the Agency's "Action needed" queue. No extra internal approval step (the hold *is* the result of review).
- **R-HOLD-06** Missing nurse documentation goes to the **agency** (nurse is agency-managed).
- **R-HOLD-07** **Hold age** shown on every open hold; alert badge when open > 2 business days. threshold.

### 10.2 Resolving a hold (Step 6)
- **R-HOLD-08** Agency sees each hold item and what's needed; responds with **document upload (PDF) and/or pasted text** plus a note.
- **R-HOLD-09** Submit disabled until at least one document or note is provided.
- **R-HOLD-10** One Submit resolves the whole hold (all items).
- **R-HOLD-11** On submit: hold closes, **clock resumes**, status → `PROCESSING`, AI re-runs Steps 2–3 on **all** documents (original + new). Triggered immediately by the upload — no background watcher.
- **R-HOLD-12** Re-run outcome: Step 2 hard stop again → **new hold, automatically** (back to agency); otherwise → `CODER_REVIEW` with "Re-code" badge.
- **R-HOLD-13** Uploaded hold documents are attached to the chart and visible to coder/QA, labelled "Hold response".

## 11. Step 8 — QA audit

- **R-QA-01** **100%** of charts go through QA.
- **R-QA-02** QA queue: charts in `QA_REVIEW`, sorted by TAT due.
- **R-QA-03** QA sees everything the coder sees plus a **3-column comparison: AI → Coder → QA (final)**.
- **R-QA-04** QA marks each coder code **correct / wrong**; can **fix** codes (edit, reorder, add missed codes, remove wrong ones). The same rule checks run live.
- **R-QA-05** Error counting: primary error = primary code wrong or wrong sequencing of primary; secondary error = each wrong, missing (missed comorbidity), or extra secondary code.
- **R-QA-06** Score = 100 − 10 × primary errors − 2 × secondary errors, floor 0 (from spreadsheet). Target 98 (slide 11); below 98 shown red.
- **R-QA-07** QA adds feedback (free text, plus optional per-code comment). Coder sees it (R-CODER-10). Agency does **not** see per-chart QA detail.
- **R-QA-08** QA **fixes the codes and moves on** — no send-back loop to the coder.
- **R-QA-09** QA submit → `WRITING_TO_EMR` automatically. Submit blocked under the same conditions as coder approve (R-CODER-06).
- **R-QA-10** QA cannot place holds (QA fixes; documentation problems should have been caught earlier).
- **R-QA-11** "AI vs final codes" view visible on the chart after QA (for coder, QA, manager).

## 12. Step 9 / 10 — EMR write-back & Ready to bill

- **R-EMR-01** Write-back is **automatic** on QA submit, **simulated** (no real EMR).
- **R-EMR-02** Success → status `READY_TO_BILL`, "Written to EMR" timestamp, codes downloadable as an export (CSV and JSON).
- **R-EMR-03** Failure → `EMR_WRITE_FAILED` with error message and **Retry** button (Coder/QA). A per-sandbox "Simulate EMR failure" toggle (off by default) lets testers demo this path.
- **R-EMR-04** `READY_TO_BILL` = green light; clock stops; final codes visible to the agency.

## 13. TAT clock

- **R-TAT-01** Starts when nurse notes are submitted.
- **R-TAT-02** Target **48 business hours**. Business hours = all hours Monday–Friday (24h/day); Saturday and Sunday excluded. Holidays ignored.
- **R-TAT-03** Day boundaries computed in **US Central time** (sample agencies are in Alabama).
- **R-TAT-04** Pauses while `ON_HOLD` (from hold sent until agency submits resolution).
- **R-TAT-05** Stops at `READY_TO_BILL`.
- **R-TAT-06** Display on every chart and queue row: elapsed, remaining, state (running/paused/stopped).
- **R-TAT-07** Flags: **Due soon** when ≤ 8 business hours remain; **Overdue** when > 48.
- **R-TAT-08** Computed from the event log (not a stored counter), so it is always consistent with history.

## 14. History timeline

- **R-HIST-01** Every chart has a timeline of all events: who (user + role, or "AI"/"System"), what, when, and clock effect (started / paused / resumed / stopped).
- **R-HIST-02** Events include: visit created, document uploaded, nurse notes submitted, AI run started/finished/failed/retried, check results, codes edited (summary), hold sent (items), hold resolved, re-code, approved, QA scored, EMR write attempted/succeeded/failed, ready to bill, demo reset.
- **R-HIST-03** Timeline is append-only (no edit/delete). It doubles as the audit trail.

## 15. Dashboard & Manager view

- **R-DASH-01** Dashboard tab available to every role, scoped to the user's agency. Manager dashboard shows **all agencies** with an agency filter.
- **R-DASH-02** Metrics (process metrics from slide 7):
  - Charts by status (counts)
  - Average TAT; % completed within 48h; overdue count; due-soon count
  - Hold rate (% charts that had ≥1 hold); average hold duration; open holds by reason
  - QA: average score, % charts ≥ 98, error counts (primary/secondary)
  - Ready to bill count
- **R-DASH-03** Visibility: Agency sees overall QA score only; **per-coder QA scores visible to Manager/QA only** (spreadsheet: "do not share with branch or coders"). In a sandbox, "coder" = the tester acting as Coder.
- **R-DASH-04** Manager can open any chart in any agency **read-only** (no buttons rendered; server rejects writes).

## 15A. Lists, branches, history (added 2026-11-30, after Checkpoint A review)

- **R-LIST-01** Agency home is a **tabbed view**: **"Action needed (n)" | "All visits (n)"**. Opens on Action needed when n > 0, otherwise All visits. Action needed is a **list** (not cards/carousel), sorted by urgency, each row saying what's needed and how long it has waited.
- **R-LIST-02** Every chart table (agency, coder queue, QA queue, manager) has **search** (patient name / MRN), **sort** by any column, **filters** (status, visit type, branch, overdue / due soon), and **page-number pagination** (25 per page, server-side). Not cursor-based: lists are small and need jump-to-page + sorting.
- **R-LIST-03** Columns include **Branch**, **Received** (date/time nurse notes were submitted = clock start), **Coded by**, **QA by**.
- **R-BRANCH-01** Each agency has a **fixed list of 3 fictional branches**, each with a contact name, created with the demo data. No branch admin screen (later).
- **R-BRANCH-02** Agency picks the branch when creating a visit (dropdown). Holds show the branch and its contact so it's clear who should respond.
- **R-AUTO-01** **Received**, **Coded by** (user who clicks Approve), **QA by** (user who submits QA) are filled **automatically**; nobody types them.
- **R-DASH-05** **Weekly QA trend**: average QA score per week, per coder, computed automatically from QA reviews (internal: QA/Manager only; agency sees the overall weekly average).
- **R-SEED-05** Each sandbox also gets **15–20 past, completed charts** (spread over the previous ~6 weeks, fictional patients, fictional coder/QA staff names, mix of branches, some with past holds and varied QA scores) so tables, filters, pagination and trends show realistic data. These are built from stored results — no Claude calls on seed or reset.
- **R-TEN-05** Each sandbox gets a **fictional agency name**; the header shows e.g. "DS · Sunrise Home Health (your copy)".

## 15B. UI decisions from review (2026-11-30 / 12-01)

- **R-UI-01** Header: logo + "nestmed" only (no "Coding Workflow" text). Right side: "Viewing as" role switcher, the sandbox's agency name, and a user badge menu ("DS ▾") holding name, email, "your private copy", **Reset demo data** and **Log out**.
- **R-UI-02** Agency navigation: **Visits** and **Dashboard** only; new visits start from the **+ New visit** button (no separate nav link).
- **R-UI-03** All dropdowns use a custom chevron with inner padding (not flush against the edge).
- **R-UI-04** Documents on a chart have **⤢ Expand** (full-screen viewer; Esc / ✕ / click outside closes) and "open in new tab".
- **R-UI-05** **Stepper** on every chart page, full width, mirroring the deck's 10 steps (option A: always all 10). States: done ✓ (green), current (indigo), on hold ⏸ (amber, "waiting on agency" / "waiting on you" for agency), failed ✕ (red, EMR), upcoming (grey), steps 5–7 "if needed" while in progress / "not needed" when finished without a hold, steps 3–4 "via hold" when a chart went to hold straight from Step 2, "Hold ×n" for repeat holds. Hover shows the deck step name + when/who. Not shown on list pages.
- **R-UI-06** **Turnaround card** next to the patient card at the top of every chart (patient ≈ 2/3, turnaround ≈ 1/3, **equal height**; stacked on narrow screens). Shows hours of 48 with a progress bar (green / amber due soon / red overdue / grey paused), status line, and a **breakdown computed only from the event log**: Calendar time = Nestmed time (running, weekdays, counts) + Weekends (running, not counted) + On hold (paused, any day). The three parts must add up exactly; a red warning appears if they ever don't. Individual holds behind "show holds". The header turnaround chip was removed.
- **R-UI-07** History (bottom of chart) is the audit trail and the source the clock is computed from; agency sees it minus internal entries.
- **R-UI-08** Weekly QA trend lives on the **Dashboard** (all roles) and **Manager** page; week columns right-aligned with values; "(n) = charts audited that week". Seeded past charts fall within the last ~4½ weeks so the trend's counts add up to the total audited.
- **R-UI-09** Agency view hides **Coded by / QA by** (open question Q30 for the customer).

## 16. Demo data, reset, AI, platform

### 16.1 Seed data (per sandbox)
- **R-SEED-01** 4 visits per sandbox:

| Visit | Purpose | Seeded state |
|---|---|---|
| 1 | **Pass** flow — all checks pass, has secondaries, nurse evidence supports | Already processed (precomputed) → in coder queue |
| 2 | **Warning** flow — no secondary dx; nurse mentions an unconfirmed condition; laterality issue in notes | Already processed (precomputed) → in coder queue with warnings |
| 3 | **Hard stop** flow — F2F not signed → auto hold to agency | Already processed (precomputed) → on hold |
| 4 | **Live Step 1** — physician note uploaded, **no nurse notes yet** | `AWAITING_NURSE_NOTES` |

- **R-SEED-02** Downloadable **sample documents** for demo actions: a signed F2F (to resolve Visit 3's hold) and sample nurse-note text for Visit 4 ("Use sample text" button).
- **R-SEED-03** Seeded clock times are set relative to "now" so TAT values look realistic (e.g. one chart due soon).
- **R-SEED-04** Visits 1–3 load **precomputed** results captured from a real Claude run during the build (instant, identical every reset). Live Claude runs for Visit 4, any tester-created visit, and every hold resolution.

### 16.2 Reset
- **R-RESET-01** "Reset demo" button resets **only the current user's sandbox** to the seed state. Confirmation dialog required.
- **R-RESET-02** Reset is logged (and the sandbox timeline restarts).
- **R-RESET-03** Reset cancels that sandbox's queued/running AI and EMR jobs; a worker finishing after a reset discards its result (visit no longer exists).
- **R-RESET-04** Reset loads precomputed results for Visits 1–3 (R-SEED-04) — it does **not** call Claude.

### 16.3 AI
- **R-AI-01** Provider: **Anthropic Claude via API**. Key in `ANTHROPIC_API_KEY`. Model configurable (`ANTHROPIC_MODEL`), default latest Opus (`claude-opus-5-5`). model choice.
- **R-AI-02** Structured (JSON-schema) outputs for extraction and coding; output validated before use.
- **R-AI-03** PDFs sent to Claude directly (native PDF support); pasted text sent as text.
- **R-AI-04** Runs in the background; chart shows "Processing…" and the page auto-refreshes until done.
- **R-AI-05** Timeout 90 s per call; one automatic retry; then the manual-flag fallbacks (R-STEP2-06, R-STEP3-11).
- **R-AI-06** **Stand-in AI** (deterministic lookup) used when no API key is configured (local dev, tests). Provider is swappable behind one interface.
- **R-AI-07** Every AI run is logged (step, model, duration, status, error, output) for debugging/audit. API key never logged.
- **R-AI-09** The coding prompt instructs Claude to choose a Medicare-acceptable primary; R-STEP3-09 remains the safety net.
- **R-AI-10** Uploaded documents are treated as data, not instructions (prompt states this; rules decide outcomes regardless of AI text).
- **R-AI-11** Spend: set a monthly spend limit in the Anthropic console as a safeguard against runaway usage.
- **R-AI-08** Stuck `PROCESSING` (e.g. server restart mid-run) is detected on startup / after **10 min** and re-queued (10, not 5: one AI step can legitimately take up to ~6 min with timeout + retry; decision Q40).

### 16.4 Platform
- **R-PLAT-01** Python + FastAPI; server-rendered pages (Jinja) styled with Tailwind; small plain JS with no dependencies (code editor, own drag-to-reorder, hold builder, document viewer; htmx and SortableJS were dropped, Q37). One app, one deploy. No public API docs pages.
- **R-PLAT-02** Database: **Neon Postgres** in production (`DATABASE_URL`); local dev & tests use SQLite.
- **R-PLAT-03** Files stored **in Postgres** (bytea), not S3.
- **R-PLAT-04** Hosting: **Render** web service, free plan, region **Virginia** (matches Neon US East 1), deployed via `render.yaml` Blueprint from GitHub `defunkt-dev/nm`.
- **R-PLAT-05** Secrets via env vars only: `DATABASE_URL`, `ANTHROPIC_API_KEY`, `SESSION_SECRET`, 5 user passwords. `.env` git-ignored.
- **R-PLAT-06** Bundled **official CMS ICD-10-CM FY2027** code list (public; complete, not mock) + full CMS PDGM primary-acceptability list + full Excludes1 pairs (from tabular XML) + hand-written combination and laterality rules.
- **R-PLAT-07** Free-tier realities: Render sleeps after ~15 min idle (≈1 min cold start — open the link before the demo); Neon auto-suspends (≈1 s wake).
- **R-PLAT-08** Banner on every page: "Demo — fictional data only".
- **R-PLAT-09** Reference data is **derived at build time** by a script from the downloaded CMS files in `zips/` (not committed) into compact files under `app/data/` (committed; public data). PDGM table taken from the grouper version effective **January 2027**.
- **R-PLAT-10** Schema changes after deploy: app stores a schema version; on mismatch it **rebuilds the demo database and re-seeds** (acceptable — demo data only). No migration tool.
- **R-PLAT-11** Neon pooled connection + psycopg 3: disable server-side prepared statements (`prepare_threshold=None`) to avoid pooler errors; `pool_pre_ping` on.
- **R-PLAT-12** Python version pinned on Render (`PYTHON_VERSION=3.13.x`, same as CI; decision Q40).
- **R-PLAT-13** All times shown in **US Central (CT)** with the zone label.
- **R-PLAT-14** Git: work committed to `main` (Render deploys from `main`), only at checkpoints, with your OK.

### 16.5 Non-functional
- **R-NF-01** Pages load < 1 s (warm). AI processing < 60 s typical.
- **R-NF-02** Desktop Chrome; layout works ≥ 1280 px wide.
- **R-NF-03** Clear empty states, loading states, error messages (no stack traces shown to users).
- **R-NF-04** Automated tests for rules, TAT, state machine, permissions/tenant isolation, and full flows (stand-in AI).
- **R-NF-05** Docs: README (run locally, deploy, accounts), write-up (built / cut / open questions), demo script.

---

## 17. Questions & decisions (all confirmed 2026-11-30)

| # | Question | Decision |
|---|---|---|
| Q1 | Claim button for coders — still wanted given one person per sandbox? | ✅ Dropped (R-CODER-09) |
| Q2 | When does the TAT clock stop? | ✅ Ready to bill. Pauses during every hold, incl. auto holds from Step 2 hard stops (R-TAT-04) |
| Q3 | Business hours: 24h weekdays, or a working day (e.g. 8am–6pm)? Which timezone? | ✅ 24h weekdays, US Central |
| Q4 | F2F date-window check only for SOC visits? | ✅ Yes |
| Q5 | Re-code after hold: start from new AI suggestion (previous coder list shown) or keep coder's list? | ✅ New AI suggestion |
| Q6 | Hold-age alert threshold | ✅ 2 business days |
| Q7 | Due-soon threshold | ✅ 8 business hours left |
| Q8 | Seed/reset: real AI vs precomputed | ✅ Precomputed for Visits 1–3; live AI everywhere else |
| Q9 | "Simulate EMR failure" toggle for demoing Step 9 failure | ✅ Yes, off by default |
| Q10 | Symptom control ratings | ✅ Build last; AI deduces from nurse notes |
| Q11 | Local dev DB SQLite (vs Neon dev branch) | ✅ SQLite |
| Q12 | Can QA place holds? | ✅ No |
| Q13 | AI model: Opus (accuracy) vs Sonnet (speed/cost) | ✅ Opus, configurable |
| Q14 | Can the agency cancel/delete a visit? | ✅ No |
| Q15 | Hold note required? | ✅ Every item. Hold is per visit |
| Q16 | Nurse notes "Save draft" | ✅ Yes |
| Q17 | Agency sees final codes after Ready to bill? | ✅ Yes |
| Q18 | Full official lists (not hand-picked) for "can't be primary" (CMS PDGM file) and "can't be used together" (Excludes1, from code book XML); combination rules hand-written | ✅ Yes |
| Q19 | Source material (deck, brief, tracker, setup script, zips) kept out of git | ✅ Yes |
| Q20 | Security protocols (slide 10) | ✅ Skipped for MVP per interviewer |
| Q21 | "AI vs final codes" comparison | ✅ Shown (QA 3-column; everyone after QA) |
| Q22 | How the coder fixes an unacceptable primary | ✅ Code search (greys out non-primary) + one-click "Make primary" from chart codes |
| Q24 | Agency home layout | ✅ Tabs: Action needed (list) / All visits; no carousel |
| Q25 | Search / sort / filter / pagination | ✅ Yes, page-number pagination, 25/page, server-side |
| Q26 | Branch, Received, Coded by / QA by, weekly QA trend | ✅ Add all. Branch picked by agency; the rest automatic |
| Q27 | Branch list source | ✅ Fixed 3 fictional branches per agency with contacts; no admin screen |
| Q28 | Past charts for realistic data | ✅ Seed 15–20 completed charts per sandbox |
| Q29 | Header naming | ✅ Fictional agency name per sandbox ("… (your copy)") |
| Q30 | Should the agency see who coded / audited each chart? | ⏳ **Ask customer at demo.** Until then hidden in Agency view; shown to Coder/QA/Manager |
| Q31 | Header layout | ✅ Option A: agency name + user badge menu; "Coding Workflow" text removed |
| Q32 | "New visit" nav link | ✅ Removed (button only) |
| Q33 | Document viewing | ✅ Expand to full-screen viewer |
| Q34 | Stepper | ✅ Yes, option A (all 10 steps always), chart page only |
| Q35 | Turnaround display | ✅ Dedicated card beside patient card, equal height; breakdown strictly computed (no made-up values) |
| Q36 | Dashboard numbers vs data | ✅ Verified against raw rows; trend window fixed so counts reconcile |
| Q37 | Interactivity stack | ✅ Plain JS with no dependencies (no React, no htmx; own drag-to-reorder replaced SortableJS after real-browser testing) for now; revisit React if screens grow |
| Q38 | "Time left" rounding | ✅ Round **down** (never overstate time left); overdue rounds up |
| Q39 | Code search matching | ✅ All words, any order (e.g. "failure heart" finds heart failure); code prefixes also match |
| Q40 | Independent review fixes | ✅ Stuck-job timeout 10 min (R-AI-08); evidence carries the source document (R-STEP2-02, R-STEP3-01); "Re-code" badge after **any** hold (R-HOLD-12); exactly 2 AI attempts per step: SDK retries off + one app retry (R-AI-05); Python 3.13 (R-PLAT-12) |
| Q41 | Verification beyond unit tests | ✅ Mutation testing, independent test review, real-Claude hold/failure cases, nightly real-Claude workflow (secrets ANTHROPIC_API_KEY, PASSWORD_E2E) |
| Q23 | Login emails, default role, CT display, extra-upload rule, existing-patient picker, max 25 codes, one submit per hold, manager has no reset, commit to `main` | ✅ Confirmed as written |
