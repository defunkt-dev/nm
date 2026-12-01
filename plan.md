# Build Plan — Nestmed Coding Workflow (MVP)

Back to [README](README.md) · [ARCHITECTURE](ARCHITECTURE.md) · [DATA_MODEL](DATA_MODEL.md) · [requirements](requirements.md) · [plan](plan.md) · [WRITEUP](WRITEUP.md) · [DEMO](DEMO.md)

What to build is in `requirements.md`; this file is **how and in what order**. Each task lists the
requirement IDs it satisfies and a **Done when** check. Order is chosen so something demoable exists
early and every later phase adds to a working app.

Demo: **2026-12-01**. Project folder: `/Users/dscs/interview-2/nm`. Repo: `git@github.com:defunkt-dev/nm.git`.

---

## Status (2026-12-01)
| Phase | State |
|---|---|
| 0–7 Setup → holds | ✅ Done (stand-in AI) |
| 8 Real Claude | ✅ Done 2026-12-01: 15/15 eval runs on intended flows; precomputed seed captured; live E2E verified |
| 9 QA · 10 EMR · 11 Dashboard/Manager · 11A Lists/branches/history · 11B UI review | ✅ Done |
| 12 Seed/reset | ✅ Done (Visits 1–3 load saved real-Claude results) |
| 13 UI polish | ✅ Done; ongoing tweaks from review |
| 14 Tests | ✅ 36 passing (rolling) |
| 15 Deploy | ✅ Live 2026-12-01 at https://nestmed-coding-workflow.onrender.com — 5 logins verified, full live Claude flow to Ready to bill, reset 1.5s |
| 16 Docs | ✅ README, ARCHITECTURE, DATA_MODEL, WRITEUP, DEMO — all cross-linked |
| E2E + CI | ✅ Playwright real-browser suite (9 tests) + GitHub Actions running all 85 tests on push |
| Test hardening | ✅ 12 gaps closed; requirement traceability (166 automated / 4 manual / 1 deferred); 100% line + branch coverage enforced in CI |
| Smoke test | ✅ `scripts/smoke.py` (17 checks) using hidden `e2e@` account; needs `PASSWORD_E2E` on Render |
| Verification | ✅ Independent review ×2, mutation testing 158/160, real-Claude hold/failure cases 18/18, nightly real-Claude workflow (needs ANTHROPIC_API_KEY + PASSWORD_E2E GitHub secrets) |
| 17 Symptom ratings | ☐ Deferred to after the demo |

## 0. Ground rules for the build

1. **Vertical first.** Get one chart from Step 1 → Ready to bill end-to-end (stand-in AI, SQLite) before adding polish.
2. **AI extracts, code decides.** Claude extracts facts and suggests codes; every pass/warn/stop and every block is a deterministic, tested rule.
3. **Server enforces everything** (roles, tenant scope, status transitions). UI only mirrors it.
4. **Tests alongside each phase**, not at the end.
5. **Commits/pushes only with your OK.** I'll stop at each checkpoint (☐ CHECKPOINT) and ask.
6. Secrets only in `.env` / Render env vars. Never printed, logged, or committed.

## 1. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Language | Python 3.12 | Matches existing setup; Render supports it |
| Web | FastAPI + Jinja2 templates | One app, server-rendered, fast to build |
| UI | Tailwind (CDN build) + plain JS (own drag-to-reorder; htmx and SortableJS dropped during the build) | Polished look, no separate frontend build |
| ORM | SQLAlchemy 2.x | Same code on SQLite (local/tests) and Postgres (Neon) |
| DB driver | psycopg 3 | Postgres on Neon (pooled connection string) |
| Auth | passlib[bcrypt] + itsdangerous signed cookie (Starlette SessionMiddleware) | Simple, secure enough |
| AI | `anthropic` Python SDK, structured outputs, native PDF input | Per R-AI-* |
| Background work | In-process worker thread + DB-backed job table | Survives page reloads; recovers stuck jobs on restart (R-AI-08) |
| Tests | pytest + httpx TestClient | Already installed pattern |
| Hosting | Render web service (free, Virginia) via `render.yaml` | Per R-PLAT-04 |

## 2. Project structure

```
nm/
  app/
    main.py              # FastAPI app, middleware, routers, startup (seed, recover jobs)
    config.py            # env settings (DATABASE_URL, keys, passwords, model, timezone)
    db.py                # engine/session, create_all
    models.py            # SQLAlchemy models (§3)
    auth.py              # login, sessions, current user/role/agency deps, permission checks
    workflow.py          # state machine + transitions + event logging
    tat.py               # business-hours clock from events
    rules/
      step2.py           # F2F checks C1–C7
      codes.py           # code exists, laterality, combination, Excludes1, unpayable primary
      qa.py              # error counting + score
    ai/
      base.py            # provider interface
      claude.py          # Claude implementation (prompts, schemas, PDFs, retry, timeout)
      standin.py         # deterministic stand-in
      jobs.py            # job queue worker
    data/
      icd10cm_codes.txt  # CMS ICD-10-CM code list (bundled)
      (generated) primary_acceptable.txt, excludes1.json; combination_rules.py, laterality.py
  scripts/
    build_reference_data.py  # zips/ → app/data/
    seed/
      seed.py            # 5 users, 5 agencies, 4 visits each, sample docs
      docs/              # sample physician notes, signed F2F PDF, sample nurse text
    routes/              # agency.py, coder.py, qa.py, manager.py, dashboard.py, charts.py, files.py
    templates/           # base.html, login, queues, chart, partials/*
    static/              # app.js (editor, drag, hold builder, viewer), small css
  tests/
  requirements.txt
  render.yaml
  .env.example           # names only, no values
  README.md
  WRITEUP.md             # built / cut / open questions / next
  DEMO.md                # demo script
  requirements.md, plan.md
```

## 3. Data model

| Table | Key fields |
|---|---|
| `agency` | id, name |
| `user` | id, agency_id, name, email, password_hash |
| `patient` | id, agency_id, name, dob, mrn |
| `visit` (chart) | id, agency_id, patient_id, visit_type, soc_date, physician_name, nurse_name, status, flags (recode, check_manually, code_manually), version (optimistic lock), created_at |
| `document` | id, agency_id, visit_id, kind (physician_note / nurse_note / hold_response / f2f), source (upload/paste/typed), filename, mime, bytes or text, uploaded_by, created_at, hold_id (nullable), locked |
| `check_result` | id, visit_id, run_id, check_code (C1–C7), outcome (pass/warn/stop), message, quote, document_id |
| `code_set` | id, visit_id, source (AI/CODER/QA), version, created_by, created_at, is_current |
| `code_line` | id, code_set_id, position, icd10, description, evidence JSON, coder_note, qa_verdict, qa_comment |
| `code_flag` | id, visit_id, run_id, kind (nurse_only / invalid_ai_code / no_nurse_evidence), text, quote |
| `hold` | id, visit_id, source (AI/CODER), status (open/resolved), created_by, sent_at, resolved_at, resolved_by, resolution_note |
| `hold_item` | id, hold_id, reason, note |
| `qa_review` | id, visit_id, primary_errors, secondary_errors, score, feedback, reviewed_by, created_at |
| `emr_write` | id, visit_id, attempt, status, error, payload JSON, created_at |
| `event` | id, agency_id, visit_id, at, actor_user_id, actor_role (AGENCY/CODER/QA/AI/SYSTEM), type, detail JSON, clock_effect (start/pause/resume/stop/none) |
| `ai_run` | id, visit_id, step (2/3), provider, model, status, attempt, duration_ms, error, output JSON |
| `job` | id, visit_id, kind, status (queued/running/done/failed), attempts, locked_at |
| `sandbox_setting` | agency_id, simulate_emr_failure |

---

## 4. Phases and tasks

Per-phase hours below are *human-equivalent effort*, kept only to show relative size. **Claude builds this; expected wall-clock ≈ 3–5 h**, gated mainly by your checkpoint reviews, prompt tuning against real Claude runs, and the Render deploy. §6 cut order applies only if we fall behind.

### Phase 0 — Setup (0.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 0.1 | Create venv in `nm/`, `requirements.txt` (fastapi, uvicorn, jinja2, sqlalchemy, psycopg[binary], passlib[bcrypt], itsdangerous, python-multipart, anthropic, python-dotenv, pytest, httpx) | R-PLAT-01 | `pip install -r requirements.txt` succeeds |
| 0.2 | `config.py` loads env; `.env.example` with variable names only; confirm `.gitignore` covers `.env` | R-PLAT-05 | App starts with `.env`; `git status` never shows `.env` |
| 0.3 | App skeleton: base template, health route `/healthz`, demo banner | R-PLAT-08 | `uvicorn` serves page locally |

### Phase 1 — Data layer & workflow core (2 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 1.1 | Models (§3), `create_all` on startup, works on SQLite + Postgres (psycopg `prepare_threshold=None`, `pool_pre_ping`) | R-TEN-02/03, R-PLAT-02/03 | Tables created on both DBs |
| 1.2 | State machine: allowed transitions table, `transition()` with version check, rejects others | R-STATE-01..05 | Unit tests for every allowed + a set of disallowed transitions |
| 1.3 | Event logging helper (actor, role, type, detail, clock effect) | R-HIST-01..03 | Every transition writes an event |
| 1.4 | TAT engine: business-hours between timestamps (Mon–Fri, US Central), pauses from events, due-soon/overdue | R-TAT-01..08 | Unit tests: weekend spans, holds spanning weekends, DST boundary, paused, stopped |

### Phase 2 — Auth, sandboxes, roles (1.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 2.1 | Seed 5 agencies + 5 users (Mo, Kit, Barak, Osama, DS) (passwords from env, hashed) | R-AUTH-01..03, R-TEN-01 | Users exist; no plaintext anywhere |
| 2.2 | Login/logout pages, session cookie (12 h, http-only, secure in prod), redirect if not logged in | R-AUTH-04..07 | Manual + test: bad password rejected, protected pages redirect |
| 2.3 | "Viewing as" switcher (Agency/Coder/QA/Manager) in header, stored in session | R-ROLE-01/02 | Switching changes nav/queues |
| 2.4 | Dependencies: `current_user`, `current_role`, `scoped_query(agency)`, `require_role(...)`, manager read-only guard | R-TEN-02, R-ROLE-06, R-DASH-04 | **Tests: user A cannot read/write user B's charts by URL; manager cannot write** |

### Phase 3 — Step 1: visits and nurse notes (1.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 3.1 | Agency: visit list (status, TAT, action needed) | R-ROLE table | List renders per sandbox |
| 3.2 | New visit form (patient, DOB, MRN, visit type, SOC date, physician, nurse) + duplicate check | R-STEP1-01, R-STEP1-08 | Duplicate rejected with link |
| 3.3 | Physician document upload (PDF ≤10 MB) or paste; view/download | R-STEP1-02/03, R-PLAT-03 | PDF stored in DB and viewable inline |
| 3.4 | Nurse notes form: free text, nurse name, visit date, save draft, submit (≥20 chars), lock after submit, "Use sample text" | R-STEP1-04..07, R-SEED-02 | Submit → PROCESSING, clock started event |

### Phase 4 — AI layer and Steps 2–3 with stand-in (2 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 4.1 | Provider interface: `extract_f2f(docs)`, `suggest_codes(docs, nurse_notes)` with typed results | R-AI-06 | Interface + stand-in pass tests |
| 4.2 | Stand-in provider (keyword lookup) | R-AI-06 | Deterministic outputs for seed visits |
| 4.3 | Job queue + worker thread; enqueue on nurse submit / hold resolve; stuck-job recovery | R-AI-04, R-AI-08 | Killing server mid-job → job re-runs on restart |
| 4.4 | Step 2 rules C1–C7, SOC-only window rule, results stored with quotes | R-STEP2-01..09 | Unit tests per check incl. boundary days (−90, +30, −91, +31) |
| 4.5 | Hard stop → auto hold (all failed checks as items, source AI) → ON_HOLD, clock paused | R-STEP2-04, R-HOLD-01/05 | Visit 3 seed lands on hold |
| 4.6 | Step 3: store AI code set (immutable), flags (nurse-only, no-nurse-evidence, invalid AI code dropped) | R-STEP3-01..06, 13 | Visit 2 shows nurse-only box |
| 4.7 | Retry once then manual flags ("Check F2F manually" / "Code manually") | R-STEP2-06, R-STEP3-11, R-AI-05 | Test with failing provider |

### Phase 5 — Code reference data & rules (1.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 5.1 | `scripts/build_reference_data.py`: read CMS files from `zips/` (already downloaded) → compact files in `app/data/`. Code list from `icd10cm_codes_2027.txt` (billable codes from `icd10cm_order_2027.txt`); fast lookup + word search index | R-PLAT-06, R-PLAT-09, R-STEP3-05/06, R-CODER-11 | `lookup("I11.0")` returns description; invalid → None; search "heart failure" returns I50.x |
| 5.2 | **Full** primary-acceptability list from grouper `tables/Versions/<Jan-2027>/RT/Diagnosis_Codes.txt` (layout per `RT_File_Layout.txt`): code without a clinical group = not acceptable as primary | R-STEP3-09 | Primary R26.89 → hard stop; same code as secondary → OK; spot-check 10 codes vs grouper docs |
| 5.3 | Combination rules (HTN+HF→I11.0, HTN+CKD→I12.x, HTN+HF+CKD→I13.x, DM+CKD→E11.22) | R-STEP3-08 | Unit tests per rule |
| 5.4 | Laterality rule (unspecified-side code + side mentioned in notes) | R-STEP3-07 | M17.10 + "right knee" → warning |
| 5.5 | **Full** Excludes1 from `icd10cm_tabular_2027.xml`: parse each `<excludes1>` note, extract referenced codes/categories (e.g. `E10.-`), expand by prefix | R-STEP3-10 | E10.9 + E11.9 → warning; unit tests; parser handles ranges/dashes |
| 5.6 | `evaluate(codes, notes)` → blocks + warnings, used by coder, QA and AI output | R-CODER-04/06 | Single function, shared everywhere |

### Phase 6 — Step 4/7 coder screen (2 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 6.1 | Coder queue (sorted by due, badges New/Re-code/Check manually/Code manually, time left) | R-CODER-01 | Queue renders |
| 6.2 | Chart screen layout: docs (PDF inline) + nurse notes, Step 2 results, warnings, nurse-only box, codes with evidence, timeline, clock | R-CODER-02, R-STEP2-09 | All sections render for seed visits |
| 6.3 | Code editor: edit (autofill/validate), add, remove, drag reorder, save; live rule re-check via htmx | R-CODER-03..05 | Reorder persists; warnings update live |
| 6.4 | Approve with blocking reasons shown | R-CODER-06 | Blocked for empty / unpayable / invalid |
| 6.5 | Re-code view: new AI list + previous coder list side-by-side | R-CODER-08, R-STATE-06 | Visible after hold round-trip |
| 6.7 | Code search box (code or words, greys non-primary at position 1) + "Make primary" one-click on blocked primary | R-CODER-11/12/13 | Fix an unpayable primary in 1 click |
| 6.6 | Stale-page protection (version check message) | R-STATE-04 | Two tabs: second action rejected |

### Phase 7 — Step 5/6 holds (1.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 7.1 | Hold form: multiple items, reason dropdown, **note required on every item**, optional link to a diagnosis, send disabled until valid | R-HOLD-02..04 | Validation enforced client + server |
| 7.2 | Send → ON_HOLD, clock pause event, agency "Action needed" queue | R-HOLD-05/06 | Appears for agency |
| 7.3 | Hold age + > 2 business-day badge | R-HOLD-07 | Badge with seeded old hold |
| 7.4 | Agency resolve: upload PDF and/or text + note; submit disabled until something provided; one submit for all items | R-HOLD-08..10, 13 | Docs attached as "Hold response" |
| 7.5 | Resolve → clock resume, PROCESSING, re-run AI on all docs → new auto hold or CODER_REVIEW + Re-code | R-HOLD-11/12 | Visit 3: upload signed F2F → goes to coder |

☐ **CHECKPOINT A** ✅ done 2026-11-30 (commit 3e23546). Review added Phase 11A.

### Phase 11A — Lists, branches, history (added after Checkpoint A review) ✅ done 2026-11-30
| # | Task | Refs | Done when |
|---|---|---|---|
| 11A.1 | Branch model (3 per agency, with contact); branch on visit; dropdown on new-visit form; branch + contact on holds | R-BRANCH-01/02 | Hold shows branch contact |
| 11A.2 | Fictional agency names per sandbox; header "Name · Agency (your copy)" | R-TEN-05 | — |
| 11A.3 | Shared table component: search, column sort, filters (status, type, branch, overdue/due soon), page-number pagination (25/page, server-side) on agency, coder, QA, manager lists | R-LIST-02/03 | Works with 20+ charts; query params keep state |
| 11A.4 | Agency home tabs: Action needed (list, by urgency) / All visits | R-LIST-01 | Opens on the right tab |
| 11A.5 | Columns: Branch, Received, Coded by, QA by (automatic) | R-LIST-03, R-AUTO-01 | — |
| 11A.6 | Weekly QA trend on dashboard (per coder internal; overall for agency) | R-DASH-05 | Trend shows 6 weeks of seeded data |
| 11A.7 | Seed 15–20 completed past charts per sandbox (stored results, varied branches/scores/holds) | R-SEED-05 | Reset restores them; no Claude calls |
| 11A.8 | Tests: pagination/filter/search, tenant scope on lists, branch on hold, trend numbers | R-NF-04 | `pytest` green |

(Checkpoint A scope: full loop Steps 1–7 locally with stand-in.)

### Phase 11B — UI review changes ✅ done 2026-12-01
Header (agency name + user menu, no product text), dropdown chevrons, no duplicate New-visit link, document Expand viewer,
10-step stepper, turnaround card + computed breakdown beside the patient card (equal height), trend alignment/window fix,
agency hides Coded by/QA by. Tests: 36 passing (incl. stepper states and breakdown balance across weekend + DST).

### Phase 8 — Real Claude (1.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 8.1 | Read Claude API reference (skill) for current SDK, structured outputs, PDF input | R-AI-01..03 | — |
| 8.2 | Prompts + JSON schemas for F2F extraction and coding (physician-confirmed only, quotes required, nurse-only list) | R-STEP2-02, R-STEP3-01..04 | Valid JSON on all seed docs |
| 8.3 | Timeout 90 s, one retry, ai_run logging (no secrets) | R-AI-05, R-AI-07 | Logged runs visible in DB |
| 8.4 | Provider selection: Claude if key present, else stand-in | R-AI-06 | Tests run without key |
| 8.5 | Evaluate on seed visits **and the Visit 3 resolution path** (original docs + sample signed F2F); tune prompts | R-SEED-01/02 | Visit 1 pass, 2 warnings, 3 hard stop, 3+signed F2F → coder, Visit 4 + sample nurse text → coder — 3 runs each |
| 8.6 | Capture precomputed results for Visits 1–3 from a real Claude run into seed fixtures (JSON in repo) | R-SEED-04, R-RESET-04 | Reset loads them with no API call |
| 8.7 | Prompt guards: acceptable primary; documents are data not instructions | R-AI-09/10 | — |

### Phase 9 — Step 8 QA (1.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 9.1 | QA queue | R-QA-02 | Renders |
| 9.2 | QA chart: AI → Coder → QA columns; correct/wrong per code; fix/add/remove/reorder; per-code comment; feedback | R-QA-03..05, 07 | Edits stored as QA code set |
| 9.3 | Score calc (−10 primary, −2 secondary, floor 0), red < 98 | R-QA-06 | Unit tests incl. floor |
| 9.4 | Submit (same blocks as approve) → WRITING_TO_EMR | R-QA-08/09 | Transition + event |
| 9.5 | Coder sees feedback; "AI vs final" view on chart | R-CODER-10, R-QA-11 | Visible after QA |

### Phase 10 — Steps 9–10 EMR & Ready to bill (1 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 10.1 | Simulated EMR writer (job), payload of final codes, success → READY_TO_BILL + clock stop | R-EMR-01/02/04 | Green status |
| 10.2 | Simulate-failure toggle (per sandbox) → EMR_WRITE_FAILED + Retry | R-EMR-03 | Retry succeeds after toggle off |
| 10.3 | Export final codes CSV + JSON | R-EMR-02 | Downloads open correctly |
| 10.4 | Agency sees final codes once Ready to bill | R-EMR-04 | Visible to agency |

### Phase 11 — Dashboard & Manager (1.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 11.1 | Metric queries (status counts, avg TAT, % ≤48h, overdue/due soon, hold rate, avg hold duration, holds by reason, QA avg, % ≥98, errors, ready to bill) | R-DASH-02 | Numbers match hand-count on seed data (test) |
| 11.2 | Dashboard page per agency; agency sees overall QA only | R-DASH-01/03 | — |
| 11.3 | Manager: all agencies, filter, drill into any chart read-only | R-DASH-01/04 | No action buttons; POSTs rejected (test) |

### Phase 12 — Seed, reset, sample docs (1 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 12.1 | Write 4 fictional visits (physician notes as PDFs + text, nurse notes) designed for pass / warning / hard stop / awaiting nurse | R-SEED-01 | Content reviewed by you |
| 12.2 | Sample signed F2F PDF + sample nurse text for live demo | R-SEED-02 | Downloadable from chart |
| 12.3 | Relative timestamps (one due soon) | R-SEED-03 | Clock values look realistic |
| 12.4 | Seed on first start per agency; Reset button (own sandbox, confirm, loads precomputed results, cancels in-flight jobs) | R-SEED-04, R-RESET-01..04, R-TEN-04 | Reset in Mo's sandbox leaves Kit's untouched; reset during processing leaves no orphan results (tests) |
| 12.5 | Schema-version check → rebuild + reseed on mismatch | R-PLAT-10 | Adding a column then restarting rebuilds cleanly |

### Phase 13 — UI polish (1.5 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 13.1 | Consistent design: header (role switcher, agency, user, reset, logout), status badges, ✅⚠️⛔ icons, clock chip | R-NF-03 | Visual pass on every page |
| 13.2 | Empty, loading ("Processing…" auto-refresh), and error states; friendly 403/404/409 | R-NF-03, R-AI-04 | No raw errors visible |
| 13.3 | History timeline styling with clock effects | R-HIST-01 | — |
| 13.4 | Check every page at 1280 px in Chrome | R-NF-02 | — |

### Phase 14 — Tests (rolling; final sweep 1 h)
Coverage targets (stand-in AI, SQLite):
- Rules: every check C1–C7, every code rule, QA score.
- TAT: weekends, holds, stop, flags.
- State machine: all allowed/disallowed transitions, version conflict.
- Security: tenant isolation (read + write by URL), manager read-only, role guards, login required.
- Flows: Visit 1 → Ready to bill; Visit 2 warnings → approve; Visit 3 hold → resolve → re-code → QA → EMR fail → retry → Ready; Visit 4 nurse submit → processing.
- Reset isolation.

**Done when:** `pytest` green.

☐ **CHECKPOINT B** ✅ done 2026-12-01 — real Claude, editor scoping fix + no-wipe safeguard, jsdom browser tests (39 passing).

### Phase 15 — Deploy (1 h)
| # | Task | Done when |
|---|---|---|
| 15.1 | `render.yaml`: web service, Python (`PYTHON_VERSION=3.12.x`), region virginia, plan free, build `pip install -r requirements.txt`, start `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, health check `/healthz`, env vars declared (`sync: false` for secrets) | File valid |
| 15.2 | Generate `SESSION_SECRET` + 5 passwords; hand them to you (not in git) | You have them |
| 15.3 | You: Render → New → Blueprint → `nm` → paste secrets → Deploy | Service live |
| 15.4 | Smoke test on live URL: log in as all 5; run full Visit 3 flow in one sandbox; confirm others untouched; manager sees all | All pass |
| 15.5 | Note cold-start: open link ~2 min before demo | In DEMO.md |
| 15.6 | You: set a monthly spend limit in the Anthropic console | Limit set |

### Phase 16 — Docs (0.75 h)
| # | Task | Refs |
|---|---|---|
| 16.1 | README: what it is, run locally, env vars, tests, deploy, accounts (no passwords) | R-NF-05 |
| 16.2 | WRITEUP.md: what we built, what we cut & why (requirements §3.2), assumptions & open questions (§17), what ships Monday, what's next | R-NF-05 |
| 16.3 | DEMO.md: 5-minute script (below) | R-NF-05 |

☐ **CHECKPOINT C** — final commit + push, live link shared.

### Phase 17 — Symptom control ratings (built last, after Checkpoint C) (0.75 h)
| # | Task | Refs | Done when |
|---|---|---|---|
| 17.1 | Add `symptom_rating` (0–4) + quote to code lines; AI deduces from nurse notes (extend coding prompt + stand-in) | R-STEP3-15 | Seed visits show ratings with quotes |
| 17.2 | Coder/QA can change rating; shown in AI → Coder → QA comparison and export | R-STEP3-15 | Edit persists; appears in export |
| 17.3 | Re-capture precomputed seed results; tests; commit/push with your OK | R-SEED-04 | `pytest` green, deployed |

---

## 5. Demo script (draft)
1. Log in as Mo → Agency view: 4 visits, dashboard glance.
2. **Visit 4 (Step 1 live):** enter nurse notes ("Use sample text") → Submit → Processing… → lands in coder queue. Clock started.
3. Switch to **Coder** → **Visit 2:** show warnings (no secondary, laterality), nurse-only "Needs physician confirmation" box, evidence quotes. Fix laterality, drag reorder, approve.
4. **Visit 3:** on hold since Step 2 (F2F unsigned), clock paused. Switch to **Agency** → upload sample signed F2F → AI re-runs → back to Coder as **Re-code**.
5. Switch to **QA** → mark one code wrong, fix it, score shows, feedback → auto EMR write → **Ready to bill** (green).
6. (Optional) Turn on "Simulate EMR failure" → show failure + Retry.
7. Switch to **Manager** → all 5 agencies, metrics, read-only.
8. Close: what's cut and why (WRITEUP.md).

## 6. Risks and fallbacks

| Risk | Mitigation |
|---|---|
| Time overrun (target 3–5 h wall-clock) | Cut order if behind: Excludes1 rule → EMR failure toggle → per-code QA comments → hold-age badge → Manager drill-down (keep metrics) → re-code side-by-side view. Core loop + logins + Claude + deploy are never cut. |
| Claude output varies run to run | Rules decide outcomes; seed docs written to be unambiguous; Phase 8.5 runs each 3×. |
| Claude slow/down during demo | Retry + manual flags; stand-in switch via env var. |
| Render cold start during demo | Open link beforehand. |
| Render restarts mid-AI job | DB job table + recovery on startup. |
| Neon connection limits/suspend | Use pooled connection string; small pool; pre-ping. |
| Excludes1 XML parsing is messy (notes are prose with code refs) | Warning-level only; parser unit-tested on sample notes; unparseable notes skipped and counted. |
| PDGM table layout misread | Follow `RT_File_Layout.txt`; spot-check known codes (e.g. I50.9 acceptable, R26.89 not). |
| Schema change after deploy breaks Neon DB | R-PLAT-10 rebuild + reseed. |
| Tester uploads a hostile/odd document | Rules decide outcomes; AI output schema-validated; documents framed as data. |
| Free-tier data resets | Data lives in Neon, so restarts don't lose it; Reset button for a clean slate. |

## 7. What I need from you during the build
- Confirm or change the Q23 defaults in requirements §17.
- Review seed visit content (task 12.1).
- OK at each ☐ CHECKPOINT to commit/push.
- Render Blueprint deploy click-through (task 15.3).
