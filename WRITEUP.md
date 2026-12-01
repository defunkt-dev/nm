# Write-up — what we built, what we cut, what's next

Back to [README](README.md) · Design: [ARCHITECTURE.md](ARCHITECTURE.md) · Tables: [DATA_MODEL.md](DATA_MODEL.md) ·
Requirements & decisions: [requirements.md](requirements.md) · Demo: [DEMO.md](DEMO.md)

## 1. In one paragraph

The services deck promises a 10-step pipeline (slide 8) and a 24–48 hour turnaround (slide 9). Behind it today is a
spreadsheet: free-text statuses, duplicate rows, hand-counted days, holds tracked on a separate tab, QA scores in another.
We built the first version of the software that runs that pipeline end to end: the agency submits a visit, Claude checks
the face-to-face documentation and suggests codes with evidence, deterministic rules decide what blocks, a coder reviews
or sends a hold back to the agency, QA audits and scores, the codes are written back and the chart turns **ready to bill**.
The 48-hour clock, holds, history and dashboard are computed from one event log, so the numbers always agree.

## 2. What we built

| Deck step | What the software does |
|---|---|
| 1 Visit created | Agency creates the visit (patient, branch, SOC date, physician note as PDF or text); nurse enters free-text notes in Nestmed (draft, then submit, which locks them). **Submitting starts the clock** |
| 2 AI validates F2F | Claude extracts facts; rules C1–C7 decide. Any hard stop (missing / unreadable note, no primary dx, home care not recommended, unsigned or undated F2F, F2F outside −90/+30 days of SOC) → **automatic hold to the agency**. No secondary dx → warning |
| 3 AI codes chart | Claude suggests ICD-10-CM codes, sequenced, each with verbatim evidence. Physician-confirmed only; nurse-only conditions go to a "Needs physician confirmation" box. Invalid codes are dropped and flagged |
| 4 Coder reviews | Edit, drag to reorder, search all 74,879 billable codes; live checks: **Medicare-unacceptable primary blocks Approve** (one-click "Make … primary"), combination codes, laterality, Excludes1 |
| 5 Hold | One hold per chart, one or more items, each with a reason and a note; clock pauses; branch contact shown |
| 6 AI watches | Agency's upload / response triggers an immediate re-check of all documents |
| 7 Coder updates | Chart returns flagged **Re-code**, with the coder's previous codes shown for reference |
| 8 QA audits | 100% of charts; AI → Coder → QA comparison; QA fixes; score −10 primary / −2 secondary; feedback to the coder |
| 9 Codes to EMR | Automatic, simulated; failure and retry handled; CSV / JSON export |
| 10 Green light | Ready to bill; clock stops; dashboard reflects it |

Across all steps: a **10-step stepper** on every chart, a **turnaround card** (Nestmed time vs weekends vs on hold, always
adding up), **History** (audit trail), queues with search / sort / filter / pagination, a **dashboard** with a weekly QA
trend, a read-only **Manager** view across agencies, and **five private copies** (one per tester) with Reset.

## 3. Key decisions and why

| Decision | Why |
|---|---|
| **AI extracts and suggests; rules decide** | Outcomes are explainable and testable; an AI slip is caught by a rule or a human instead of silently passing |
| Holds are **per chart**, with itemised reasons + required notes | The agency gets one actionable list; the spreadsheet's "what we need" column, structured |
| **Clock computed from the event log** | No hand-counted days; the clock, breakdown and history can't disagree |
| Business hours = Mon–Fri, all day, US Central; paused during holds; stops at ready to bill | Matches the deck's "pauses for charts on hold" and "excludes weekends" |
| QA fixes codes itself (no send-back loop) | Faster turnaround; matches the deck's "real-time feedback" |
| Official CMS data (FY2027 code list, PDGM groups, Excludes1) bundled | Real validation, no network dependency, rebuildable by script |
| Private copy per tester + Manager read-only | Five people can try it at once without stepping on each other |
| Demo visits load saved real-Claude results | Reset is instant and free; live Claude still runs on new visits and hold responses |
| One service (FastAPI + server-rendered pages + small JS), Postgres job queue | Least moving parts to build, deploy and debug; easy to split later |

## 4. What we cut, and why

| Cut | Why |
|---|---|
| Background document watcher / QHIN (slide 6) | Upload-triggered re-check covers the flow; watchers need integrations |
| Real EMR integration | No EMR access (slide 10); write-back is simulated with export |
| Claim submission / billing | The agency's job; we stop at ready to bill |
| OASIS review and plan-of-care review (slides 15–16) | Separate services; coding only |
| PDGM payment calculation, payers other than Medicare | Medicare only; PDGM used only to validate the primary |
| Notifications (email / SMS) | Queues and "Action needed" cover it in-app |
| User admin, password reset, SSO | Five fixed demo accounts |
| S3 file storage | PDFs stored in Postgres; easy switch later |
| QA ramp-up phases (100% → 10%) (slide 11) | 100% QA for the MVP |
| Holidays in the clock; "counted from next business day" (slide 9) | Weekends only |
| Business metrics (case-mix, functional status) (slide 7) | Process metrics only |
| Security protocols (slide 10) | Out of scope for the MVP per the interviewer; we still use fake data, hashed passwords, secrets in env vars and per-agency isolation |
| Symptom control ratings (slide 14) | Planned last (Phase 17); data model already has the fields |
| Reopening a chart after ready to bill (new documents, claim denial) | Not in scope; noted as next |

## 5. Assumptions we made

- One payer: Medicare. One clock target: 48 business hours. Due soon at ≤ 8 hours left; hold-age alert after 2 business days.
- F2F date window applies to **SOC** visits only.
- The nurse is agency staff; nurse documentation problems are sent to the **agency**.
- After a hold, the coder starts from the AI's new suggestion (their previous list shown alongside).
- QA can't place holds; documentation problems should be caught earlier.
- Agency doesn't see per-chart QA detail or per-coder scores.
- Each agency has three fixed branches with contacts (no admin screen).

Full list with IDs: [requirements.md §17](requirements.md#17-questions--decisions-all-confirmed-2026-11-30).

## 6. Open questions for the customer

| # | Question |
|---|---|
| Q30 | Should the agency see **which coder and QA reviewer** worked each chart? (Hidden for now) |
| — | Should **holidays** pause the clock, and which ones? |
| — | Who on the agency side answers holds: the branch contact, a central intake team, or the nurse directly? |
| — | Should F2F checks differ for **ROC / Recert / SCIC** visits? |
| — | When do you want QA sampling to drop below 100% (slide 11 ramp)? |
| — | What happens after **ready to bill** if new documents arrive or Medicare denies the claim: reopen the chart? |
| — | Which **EMR** do you use (the tracker mentions HCHB), and how should write-back work? |
| — | Do you need **symptom control ratings** coded now (slide 14)? |
| — | Should the turnaround clock start at nurse submit (current) or when *all* documents are present? |

## 7. Quality evidence

- **331 automated tests, 100% line and branch coverage, every requirement traced to a test, run by GitHub Actions on every push**: rules, clock (weekends, holds, daylight saving), worker
  recovery, Claude connection with a faked API, every flow end to end on the server, tenant security, browser-level
  editor checks, and a **real-browser suite (Playwright + Chromium)** that clicks through the demo path.
- **Claude evaluation:** 15 of 15 runs on the demo cases and 18 of 18 runs on purpose-built hold / failure documents
  (unreadable, no primary, home care not indicated, F2F out of window, multiple stops, laterality) landed on the
  intended outcome, with valid source-document references; re-run nightly on GitHub.
- **Mutation testing:** 158 of 160 planted bugs caught (the 2 left cannot change behaviour).
- **Independent review:** a separate reviewer agent checked every requirement against its tests twice; its findings
  led to stricter tests and to fixing real bugs: a lost second flash message, a 500 on a malformed request, input
  validated before login, a missing "New" badge, unclear stale-page messages, public API docs pages, and
  double-counted AI retries.
- **Live site smoke test:** all 5 logins, a full live-Claude flow to ready to bill, Manager view, export, Reset (~1.5 s).

Details: [ARCHITECTURE.md §13](ARCHITECTURE.md#13-testing).

## 8. Known limitations

- Free hosting: the site sleeps after ~15 minutes idle (first load ≈ 1 minute).
- Claude's suggestions vary slightly run to run (e.g. an optional extra Z-code); the coder and QA steps exist for this.
- Some rule lists are hand-written where no official list exists (combination codes, laterality); Excludes1 is parsed
  from note text, so notes without a code reference (148) are skipped.
- No CSRF tokens or login rate limiting.
- Clinical correctness of Claude's codes is checked against our own expected answers, not yet by a certified coder.
- Known test gaps (cosmetic, from the second independent review; agreed to leave for now): sorting by every column on
  every list, stepper colours and hover text, header details, turnaround progress-bar colours, and a few display-only
  checks (e.g. the "Written to EMR" timestamp, "show holds" toggle). Data, workflow and security behaviour is covered.

## 9. What ships next

| When | What |
|---|---|
| Monday | Answers to the open questions folded in; Playwright end-to-end suite; saved live smoke test; symptom control ratings |
| Next 2 weeks | Real EMR write-back for the customer's EMR; holiday calendar; QA sampling ramp; reopen-after-ready flow; notifications to branch contacts |
| Later | Document watcher / QHIN; SSO and user admin; S3 storage; separate worker service; migrations; security protocols from slide 10 |

Production changes in detail: [ARCHITECTURE.md §14](ARCHITECTURE.md#14-limits-and-what-would-change-for-production).
