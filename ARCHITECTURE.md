# Architecture — Nestmed Coding Workflow (MVP)

Back to [README](README.md) · [ARCHITECTURE](ARCHITECTURE.md) · [DATA_MODEL](DATA_MODEL.md) · [requirements](requirements.md) · [plan](plan.md) · [WRITEUP](WRITEUP.md) · [DEMO](DEMO.md)

How the app is built and how its parts work together, including everything that runs in the background.
Companion docs: `DATA_MODEL.md` (tables, fields), `requirements.md` (what and why, with IDs), `plan.md` (build order),
`README.md` (run / test / deploy).

---

## 1. System context

```mermaid
flowchart LR
    subgraph People["Testers (5 logins, one private copy each)"]
        A["Agency view<br/>visits, nurse notes, holds"]
        C["Coder view<br/>review, re-code, holds"]
        Q["QA view<br/>audit, score"]
        M["Manager view<br/>read-only, all agencies"]
    end
    subgraph Render["Render web service (Virginia, free plan)"]
        APP["FastAPI app<br/>pages + forms + JSON endpoints"]
        W["Background worker<br/>(threads in the same process)"]
    end
    NEON[("Neon Postgres<br/>AWS us-east-1<br/>all data + uploaded PDFs")]
    CLAUDE["Anthropic API<br/>Claude Opus 5.5"]
    REF["Bundled reference data<br/>ICD-10-CM FY2027, PDGM groups, Excludes1"]

    A & C & Q & M -->|HTTPS| APP
    APP <--> NEON
    W <--> NEON
    W -->|"Step 2 extraction, Step 3 coding"| CLAUDE
    APP --- REF
    W --- REF
```

- **One deployable:** a single Python process serves the web pages **and** runs the background worker.
- **One database:** Neon Postgres holds everything: charts, documents (PDF bytes included), history, the job queue.
- **One external dependency at runtime:** the Anthropic API, used only by the background worker.
- **Reference data ships with the code** (`app/data/`), so code checks never call the network.

## 2. Components

```mermaid
flowchart TB
    subgraph Web["Web layer (app/routes/web.py, app/templates, app/static)"]
        R1["Auth + role switch<br/>login, logout, Viewing as"]
        R2["Agency routes<br/>new visit, documents, nurse notes, hold response"]
        R3["Coder / QA routes<br/>save, approve, hold, QA submit, EMR retry"]
        R4["Read routes<br/>chart, queues, dashboard, manager, exports, documents"]
        UI["Browser JS (app.js, no dependencies)<br/>code editor, live checks, hold builder, doc viewer"]
    end
    subgraph Core["Domain core"]
        AUTH["auth.py<br/>session, tenant scoping, role guards"]
        WF["workflow.py<br/>state machine, optimistic lock, event log, enqueue"]
        PIPE["pipeline.py<br/>gather inputs, run AI, apply results, EMR write"]
        RULES["rules/<br/>step2.py C1-C7, codes.py, qa.py"]
        TAT["tat.py<br/>business-hours clock + breakdown"]
        VIEWS["views.py<br/>chart context, stepper, lists, metrics, trend"]
    end
    subgraph AI["AI layer (app/ai)"]
        BASE["base.py<br/>Provider interface"]
        CL["claude.py<br/>prompts, JSON schemas, PDFs, fallback"]
        SI["standin.py<br/>deterministic, no key needed"]
        JOBS["jobs.py<br/>DB job queue, worker loop, recovery"]
    end
    subgraph Data["Data"]
        MODELS["models.py (SQLAlchemy)"]
        REFD["codes_ref.py + app/data/*"]
        SEED["seed/ content, history, precomputed.json"]
    end
    R1 & R2 & R3 & R4 --> AUTH
    R2 & R3 --> WF
    R3 --> RULES
    R4 --> VIEWS
    UI -->|"fetch: /codes/check, /api/codes, status.json"| R3 & R4
    WF --> JOBS
    JOBS --> PIPE
    PIPE --> BASE
    BASE --> CL & SI
    PIPE --> RULES
    RULES --> REFD
    VIEWS --> TAT
    WF & PIPE & VIEWS --> MODELS
```

| Module | Responsibility |
|---|---|
| `app/main.py` | App factory, session middleware, startup (schema check, seeding, worker start, recovery), error pages |
| `app/config.py` | All settings from env vars; picks SQLite locally and Neon on Render |
| `app/auth.py` | Password check (bcrypt), session → user + role, `load_visit()` tenant guard, Manager read-only guard |
| `app/workflow.py` | Allowed status transitions, version check, event logging, job enqueue |
| `app/pipeline.py` | Steps 2–3 orchestration and result application; Step 9 simulated EMR write |
| `app/rules/` | Deterministic decisions: F2F checks, code checks, QA scoring |
| `app/tat.py` | Turnaround clock and breakdown computed from the event log |
| `app/views.py` | Read models for pages: chart context, stepper, filtered/sorted/paged lists, metrics, weekly trend |
| `app/ai/` | Provider interface, Claude and stand-in providers, job queue + worker |
| `app/codes_ref.py` | In-memory ICD-10-CM table (lookup, search, primary acceptability) |
| `app/seed/` | Demo content, 18 past charts per copy, saved Claude results, Reset |

## 3. Design principles

1. **AI extracts, rules decide.** Claude returns facts and suggestions as schema-validated JSON. Every pass / warning /
   hard stop / block is a tested Python rule. A wrong AI answer can be caught by a rule or a human, and can't silently
   decide an outcome.
2. **Server enforces everything.** Roles, tenant isolation, status transitions and validation live on the server; the UI
   only mirrors them (greyed buttons are convenience, not protection).
3. **History is the source of truth for time.** The clock is never stored; it is recomputed from `event` rows with a
   `clock` value, so the displayed time always agrees with the History.
4. **Slow work never blocks a request.** AI calls run in the background; pages poll a tiny status endpoint.
5. **Fail safe.** AI failure → retry once → chart goes to the coder flagged "check / code manually". Missing code list →
   save refused, never wiped. Stale page → action refused.

## 4. Request lifecycle (synchronous path)

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant MW as Session middleware
    participant R as Route (web.py)
    participant AU as auth.py
    participant WF as workflow.py
    participant DB as Postgres

    B->>MW: POST /visits/{id}/codes (form + version + codes_json)
    MW->>R: request + signed session (user_id, role)
    R->>AU: current(request) → user, role
    R->>AU: require_role(CODER), then load_visit(id, write=True)
    AU->>DB: SELECT visit, then check agency_id matches the user's agency
    R->>WF: transition(visit, QA_REVIEW, expected_version)
    WF-->>R: StaleError / WorkflowError → flash message + redirect
    WF->>DB: UPDATE status and version+1, INSERT event
    R->>DB: COMMIT (one transaction per request)
    R-->>B: 303 redirect → GET chart page (flash shown once)
```

- Every write handler runs in **one database transaction** (`db.session_scope()`); any error rolls the whole action back.
- Forms use **POST → redirect → GET**, so refreshing never re-submits.
- **Optimistic locking:** each form carries the chart `version` it was rendered with. If the chart changed meanwhile
  (another tab, the worker), the action is refused with "This chart changed since you opened it."

## 5. Background processing (the worker)

### 5.1 What runs in the background

| Job kind | Created when | Does | Ends in |
|---|---|---|---|
| `ai_process` | Agency submits nurse notes; agency responds to a hold | Step 2 (F2F extraction by Claude → rules C1–C7) and Step 3 (coding by Claude → code checks) | `ON_HOLD` (automatic hold) or `CODER_REVIEW` |
| `emr_write` | QA submits; someone clicks Retry | Step 9 simulated EMR write (honours the "Simulate EMR failure" switch) | `READY_TO_BILL` or `EMR_WRITE_FAILED` |

### 5.2 Queue design

- The queue is the **`job` table** in Postgres. There's no separate broker (Redis, SQS), which keeps the deploy to one
  service and survives restarts because jobs are rows.
- **Enqueue** happens inside the same transaction as the status change that needs it (e.g. `AWAITING_NURSE_NOTES →
  PROCESSING` + `INSERT job`), so a chart can never be "processing" without a job, or vice versa.
- **Claim** is an atomic conditional update:
  `UPDATE job SET status='running', locked_at=now, attempts=attempts+1 WHERE id=:id AND status='queued'`.
  Only the caller whose update changed one row owns the job, so two workers (or two instances) never run it twice.

### 5.3 Worker loop

```mermaid
flowchart TB
    START(["App startup"]) --> REC0["recover()"] --> LOOP
    LOOP{"Every loop"} -->|"60 s since last"| REC["recover():<br/>• running jobs locked > 10 min → queued<br/>• PROCESSING / WRITING_TO_EMR charts with no pending job → enqueue"]
    REC --> CLAIM
    LOOP --> CLAIM["claim oldest queued job<br/>(atomic UPDATE)"]
    CLAIM -->|"got one"| THREAD["start a thread: run_job(id)"] --> LOOP
    CLAIM -->|"none"| WAIT["wait ≤ 1 s<br/>(woken early by jobs.wake() after a request enqueues)"] --> LOOP
```

- The loop runs in a **daemon thread** started at app startup (`jobs.start_worker()`). Set `DISABLE_WORKER=1` to turn it
  off (the tests do this and run jobs synchronously with `jobs.drain()`).
- **Each job runs in its own thread**, so one slow Claude call doesn't hold up other testers' charts. In practice
  ~5 testers produce a handful of concurrent jobs.
- A request that enqueues a job calls **`jobs.wake()`**, so processing starts immediately instead of on the next tick.

### 5.4 Running one AI job (three phases, no DB connection held during AI calls)

```mermaid
sequenceDiagram
    autonumber
    participant J as run_job (thread)
    participant DB as Postgres
    participant P as pipeline.run_ai
    participant AI as Claude (or stand-in)
    participant R as rules

    J->>DB: Phase 1 (short txn): load job + visit, check status == PROCESSING,<br/>read documents + nurse notes, remember visit.version
    J->>P: Phase 2 (no DB): run_ai(provider, docs, nurse notes, SOC, visit type)
    P->>AI: extract_f2f (retry once on failure)
    AI-->>P: JSON facts (or error)
    P->>R: run_checks C1–C7
    alt any hard stop
        P-->>J: bundle (Step 3 skipped)
    else pass / warnings
        P->>AI: suggest_codes (retry once on failure)
        AI-->>P: JSON codes + nurse-only conditions (or error)
        P-->>J: bundle
    end
    J->>DB: Phase 3 (short txn): re-read visit + job
    alt visit deleted (Reset) / status or version changed
        J->>DB: mark job done, discard results
    else unchanged
        J->>DB: apply_results(): round+1, ai_run logs, check_results,<br/>auto-hold OR code sets + flags, status change, events
        J->>DB: mark job done
    end
```

- **No database connection is held while waiting for Claude** (calls take ~4–20 s), so the small connection pool is never
  exhausted.
- **Stale results are discarded:** if the tester reset their copy or the chart moved on while the AI was running, nothing
  is written. Reset also deletes that copy's jobs.
- **Any unexpected exception** marks the job `failed` with the error text; the worker keeps going.

### 5.5 Failure handling summary

| Failure | What happens | Where |
|---|---|---|
| Claude timeout / 5xx / 429 / network | SDK retries (up to 2) inside one attempt; then our retry once; then the step's result is "error" | `claude.py`, `pipeline._call` |
| Claude refuses | Server-side fallback model answers; if the whole chain refuses → treated as an error | `claude.py` (`fallbacks: "default"`) |
| Invalid / truncated JSON | Error → same retry path | `claude.py` |
| Step 2 failed after retry | Chart → `CODER_REVIEW` flagged **Check F2F manually** | `pipeline.apply_results` |
| Step 3 failed after retry | Chart → `CODER_REVIEW` flagged **Code manually**, empty list | `pipeline.apply_results` |
| AI suggests a code that doesn't exist | Dropped and shown as a flag | `pipeline.apply_results` |
| Server restarts mid-job | Job left `running`; `recover()` re-queues it after 10 min; charts in PROCESSING without a job get one | `jobs.recover` |
| Tester resets mid-job | Visit and jobs deleted; worker discards its result | `jobs.run_job`, `seed.reset_agency` |
| EMR write fails | `EMR_WRITE_FAILED` + Retry button | `pipeline.emr_write` |
| Bug in a job | Job `failed` with error; worker continues. If the chart is still `PROCESSING` / `WRITING_TO_EMR`, `recover()` enqueues a fresh job within ~60 s, so a persistent bug retries once a minute (visible in the `job` table) until fixed | `jobs.run_job`, `jobs.recover` |

Worst-case Claude time for one step: 2 attempts × up to 3 SDK tries × 90 s timeout. Typical: 4–20 s per step.

### 5.6 How the browser follows background work

The chart page shows "Processing…" and polls `GET /visits/{id}/status.json` every 2 s; when the status changes it reloads.
Nothing else polls.

## 6. AI layer

| Aspect | Design |
|---|---|
| Interface | `Provider.extract_f2f(docs, soc_date, visit_type)` and `Provider.suggest_codes(docs, nurse_notes, extraction)` return plain dicts |
| Selection | `ClaudeProvider` when `ANTHROPIC_API_KEY` is set (and `AI_PROVIDER` isn't `standin`); otherwise `StandInProvider` (keyword rules; used in tests and offline) |
| Model / effort | `claude-opus-5-5` (env `ANTHROPIC_MODEL`); effort **medium** for F2F extraction, **high** for coding |
| Output | Structured outputs: `output_config.format = json_schema` with strict schemas (`F2F_SCHEMA`, `CODES_SCHEMA`) |
| Documents | PDFs sent natively as base64 `document` blocks; pasted text as text blocks; listed oldest first, hold responses labelled (a later signed copy supersedes an unsigned one) |
| Prompt safety | System prompts state that documents are data, never instructions (R-AI-10); outcomes are decided by rules anyway |
| Refusals | Server-side fallback (`server-side-fallback-2026-07-01`, `fallbacks: "default"`) |
| Logging | Every call → `ai_run` row (step, model, status, attempt, duration, error, raw output); the API key is never logged |
| Quality check | `scripts/eval_claude.py` runs the demo cases against the real API (15/15 on intended flows); `--save` refreshes the saved seed results |

## 7. Rules engine

| Rule set | File | Decides |
|---|---|---|
| F2F checks C1–C7 | `rules/step2.py` | Note present / readable / primary dx / home care recommended / signed and dated / F2F within −90…+30 days of SOC (SOC visits) → **hard stop**; no secondary dx → **warning**. Hard-stop messages become hold notes |
| Code checks | `rules/codes.py` | **Block:** empty list, > 25 codes, duplicate, not a billable FY2027 code, primary not acceptable to Medicare (PDGM group). **Warn:** unspecified side when notes give a side (suggests the exact code), combination codes (I11/I12/I13, E11.22), Excludes1 pairs |
| QA scoring | `rules/qa.py` | Primary error (0/1), secondary errors (wrong + missing + extra, replacement counts once), score `max(0, 100 − 10p − 2s)`, per-code verdicts |

The same `evaluate()` runs on the AI's output, live in the editor (`POST /visits/{id}/codes/check`) and on Approve /
QA Submit, so the UI and the server always agree.

## 8. Turnaround clock

- Events carry `clock` ∈ {`start`, `pause`, `resume`, `stop`}: nurse submit → start; hold sent → pause; hold answered →
  resume; ready to bill → stop.
- **Business time** = time on Monday–Friday in US Central (`America/Chicago`), measured in UTC so daylight-saving changes
  are exact. Holidays are ignored.
- **Breakdown** splits received → finished (or now) into Nestmed time (running, weekdays), weekends (running, Sat/Sun) and
  on hold (paused); the three always add up to calendar time, enforced by tests and a visible warning.
- Flags: due soon ≤ 8 business hours left; overdue > 48.

## 9. Security and tenancy

| Concern | Design |
|---|---|
| Authentication | Email + password; bcrypt hashes; passwords supplied by env vars (rotated on restart if changed) |
| Session | Starlette signed cookie (`SESSION_SECRET`), 12 h, HTTP-only, `Secure` on Render, `SameSite=Lax` |
| Roles | "Viewing as" stored in the session; route guards `require_role(...)` |
| Tenant isolation | Every visit fetch goes through `load_visit()`: another agency's chart → 404 (doesn't reveal it exists); Manager may read any agency, never write |
| Secrets | Only in env vars / `.env` (git-ignored); never logged |
| Uploads | PDF only (magic-byte check), ≤ 10 MB, stored in Postgres, served back only through the tenant guard |
| Output escaping | Jinja auto-escaping; flash messages are plain text; JS builds HTML with an escape helper |
| Known gaps (MVP) | No CSRF tokens (SameSite=Lax mitigates cross-site POSTs in modern browsers); no rate limiting on login; no password reset / SSO; deck's security protocols (slide 10) out of scope |

## 10. Data, seeding and reset

- **Schema:** created by SQLAlchemy at startup. A `meta.schema_version` mismatch drops and rebuilds the demo database
  (no migrations, acceptable for demo data).
- **First start:** 5 agencies (one per tester), 3 branches each, 22 charts each = 4 demo visits + 18 completed past
  charts (fictional, spread over the last ~4½ weeks).
- **Demo visits 1–3** load **saved real-Claude results** (`app/seed/precomputed.json`), so Reset is instant and free;
  visit 4, tester-created visits and every hold response call Claude live.
- **Reset** (per tester): deletes that copy's jobs, events, visits (cascading to everything attached) and patients,
  then re-seeds. Other copies are untouched. ~1.5 s on Render.

## 11. Reference data pipeline

```mermaid
flowchart LR
    Z1["CMS ICD-10-CM FY2027<br/>code descriptions (zip)"] --> S
    Z2["CMS ICD-10-CM FY2027<br/>tabular XML (zip)"] --> S
    Z3["CMS Home Health grouper<br/>v08.0.27 tables (zip)"] --> S
    S["scripts/build_reference_data.py<br/>(0.2 s)"] --> D1["icd10cm_2027.tsv.gz<br/>98,403 codes, billable flag,<br/>PDGM clinical group"]
    S --> D2["excludes1.json<br/>6,792 rules"]
    S --> D3["clinical_groups.json"]
    D1 & D2 & D3 --> L["codes_ref.py / rules/codes.py<br/>loaded once into memory"]
```

The zips live in `zips/` (not committed); the derived files are committed. A test re-runs the build and checks it
reproduces the committed files exactly. The grouper table used is version 07.2.26 (effective Oct–Dec 2026).

## 12. Deployment

| Piece | Setting |
|---|---|
| Hosting | Render web service via `render.yaml` Blueprint; region Virginia; free plan; auto-deploy on push to `main` |
| Build / start | `pip install -r requirements.txt` / `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| Health check | `GET /healthz` |
| Database | Neon Postgres (AWS us-east-1), pooled connection string; psycopg 3 with prepared statements disabled (pooler-safe), `pool_pre_ping`, pool 5 + 5 overflow |
| Env vars | `DATABASE_URL`, `ANTHROPIC_API_KEY`, `SESSION_SECRET` (generated), `PASSWORD_MO/KIT/BARAK/OSAMA/DS`, `ANTHROPIC_MODEL`, `PYTHON_VERSION` |
| Free-tier behaviour | Render sleeps after ~15 min idle (≈1 min cold start); Neon auto-suspends (≈1 s wake). Data persists across deploys |
| Spend guard | Anthropic workspace spend limit ($20/month) |

## 13. Testing

| Layer | Tests |
|---|---|
| Unit | Rules (C1–C7 incl. day boundaries, code rules, QA score), clock + breakdown (weekends, holds, DST), stepper, PDF helper, reference data, build script, metrics on a hand-built dataset |
| AI layer | Claude provider with a faked client (request shape, every failure mode), retry and manual-flag fallback |
| Worker | Recovery of stuck/lost jobs, reset during processing, stale results, crash isolation |
| Server-side end-to-end | Every flow through the real routes and database with the stand-in AI; security / tenancy; lists, exports |
| Browser-level | jsdom loads the real Coder / QA pages with the real scripts and checks the editor starts and submits |
| Real-browser end-to-end | Playwright + Chromium against a separate app process (throwaway SQLite, stand-in AI, test passwords): login and menu, tabs / search / filter, nurse submit → background processing, coder search + drag + unacceptable-primary block + Make primary + approve, hold builder, agency PDF upload, QA edit → score → ready to bill, document viewer, Manager pagination + read-only (`tests/e2e/`) |
| Live | `scripts/smoke.py`: wakes the site, checks all logins, runs one full real-Claude flow to ready to bill in the hidden `e2e@` test account (reset before and after); `scripts/eval_claude.py` (real Claude quality check on the demo cases) |

331 tests, **100% line and branch coverage** of `app/`, and **requirement traceability**: every requirement ID in
`requirements.md` maps to the tests that prove it (`tests/traceability.py`; 166 automated, 4 manual with reasons,
1 deferred). **Mutation testing** (`scripts/mutate.py`, dependency-free, runs on a copy): 158 of 160 deliberately
planted bugs in the rules, clock, QA scoring and state machine are caught; the 2 survivors are documented equivalent
mutants. Two **independent reviews** of tests against requirements (by a separate agent without the author's
reasoning) drove the strict tests in `tests/test_strict.py`. **Real Claude**: 15/15 demo-case runs and 18/18
hold/failure-case runs land on the intended outcome (`scripts/eval_claude.py`, `--holds`); repeated nightly. CI: GitHub Actions runs everything on every push to `main` (`.github/workflows/ci.yml`), Python 3.13 like
Render, and fails on any test failure, coverage below 100% or an untraced requirement; traces and screenshots uploaded on failure. Smoke test: `scripts/smoke.py` (17 checks).

## 14. Limits and what would change for production

| MVP choice | Why it's fine now | Production change |
|---|---|---|
| Worker threads inside the web process | One small service, ≤ 5 testers | Separate worker service; `SELECT … FOR UPDATE SKIP LOCKED` or a managed queue; autoscaling |
| Files in Postgres | Small PDFs, one less service | S3 (or equivalent) with signed URLs, virus scanning |
| No migrations (rebuild on schema change) | Demo data only | Alembic migrations |
| Fixed 5 accounts, password login | Demo testers | SSO, user admin, password reset, MFA |
| Simulated EMR write | No EMR access | Real EMR integrations / RPA, idempotent writes |
| Upload-triggered re-check | No integrations | QHIN / EMR document watchers (deck slide 6) |
| No CSRF tokens, no rate limits | Demo, SameSite=Lax | CSRF tokens, login throttling, audit export, PHI controls (slide 10) |
| Free Render plan | Demo | Paid instance (no sleep), staging environment, monitoring and alerts |
