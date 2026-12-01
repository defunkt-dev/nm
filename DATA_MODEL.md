# Data model — low-level design

Back to [README](README.md) · [ARCHITECTURE](ARCHITECTURE.md) · [DATA_MODEL](DATA_MODEL.md) · [requirements](requirements.md) · [plan](plan.md) · [WRITEUP](WRITEUP.md) · [DEMO](DEMO.md)

Source of truth: `app/models.py` (SQLAlchemy 2.x). Schema version **2** (`meta.schema_version`).
Production database: Neon Postgres. Local dev and tests: SQLite. Requirement IDs refer to `requirements.md`.

## 1. Conventions

| Topic | Rule |
|---|---|
| Primary keys | `id` integer, auto-increment, every table except `meta` |
| Timestamps | **Naive UTC** (`TIMESTAMP WITHOUT TIME ZONE`). Converted to US Central only for display and business-hour maths |
| Nullability | Columns are `NOT NULL` unless marked *nullable* below. Text columns default to `''` rather than NULL |
| Defaults | Applied by the application (SQLAlchemy `default=`), not as database defaults |
| Enums | Stored as plain strings; allowed values are enforced in code (`app/models.py`, `app/workflow.py`), not by DB check constraints |
| Tenancy | Every business row is scoped to an `agency` (one agency = one tester's private copy). Rows carry `agency_id` directly, or reach it through `visit_id` / `hold_id` / `code_set_id` (R-TEN-02) |
| Deletes | Foreign keys cascade from `agency` and `visit`, so deleting a visit removes everything attached to it (used by Reset, R-RESET-03) |
| Migrations | None. On a schema-version mismatch the app drops and rebuilds the demo database and re-seeds (R-PLAT-10) |
| Type mapping (Postgres) | `String(n)` → `VARCHAR(n)`, `Text` → `TEXT`, `LargeBinary` → `BYTEA`, `JSON` → `JSON`, `Date` → `DATE`, `DateTime` → `TIMESTAMP`, `Boolean` → `BOOLEAN`, `Integer` → `INTEGER` |

## 2. Entity relationships

```mermaid
erDiagram
    agency ||--o{ branch : has
    agency ||--o{ user_account : "owned by (1 tester)"
    agency ||--o{ patient : has
    agency ||--o{ visit : has
    patient ||--o{ visit : "is seen in"
    branch |o--o{ visit : "handles"
    visit ||--o{ document : has
    visit ||--o{ ai_run : "processed by"
    visit ||--o{ check_result : "F2F checks"
    visit ||--o{ code_set : "AI / coder / QA versions"
    code_set ||--o{ code_line : contains
    visit ||--o{ code_flag : "AI flags"
    visit ||--o{ hold : has
    hold ||--o{ hold_item : lists
    hold |o--o{ document : "answered with"
    visit ||--o{ qa_review : "scored by"
    visit ||--o{ emr_write : "written by"
    visit ||--o{ event : "history"
    agency ||--o{ event : "sandbox events"
    visit ||--o{ job : "background work"
```

## 3. Tables

### 3.1 `meta` — schema bookkeeping
| Column | Type | Notes |
|---|---|---|
| key | VARCHAR(50) PK | e.g. `schema_version` |
| value | VARCHAR(200) | e.g. `2` |

### 3.2 `agency` — one tester's private copy (sandbox)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| name | VARCHAR(100) | Fictional, e.g. "Cedar Valley Home Care" (R-TEN-05) |
| simulate_emr_failure | BOOLEAN, default false | Demo switch for Step 9 failures (R-EMR-03); reset to false on Reset |

### 3.3 `branch` — agency branches (R-BRANCH-01)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| agency_id | FK → agency.id, ON DELETE CASCADE, indexed | |
| name | VARCHAR(100) | Birmingham East / Huntsville / Mobile |
| contact_name | VARCHAR(120), default '' | Shown on holds (R-BRANCH-02) |
| contact_phone | VARCHAR(40), default '' | Fictional 555 numbers |

### 3.4 `user_account` — logins (R-AUTH-*)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| agency_id | FK → agency.id | The user's private copy |
| key | VARCHAR(30), **unique** | `mo`, `kit`, `barak`, `osama`, `ds` |
| name | VARCHAR(100) | Display name; recorded as the actor in history |
| email | VARCHAR(200), **unique** | `{key}@nestmed.demo` |
| password_hash | VARCHAR(200) | bcrypt. Re-hashed on startup if the `PASSWORD_{KEY}` env var changed |

The role ("Viewing as") is **not** stored here; it lives in the signed session cookie (R-ROLE-01/02).

### 3.5 `patient`
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| agency_id | FK → agency.id, CASCADE, indexed | |
| name | VARCHAR(120) | Fictional |
| dob | DATE, *nullable* | |
| mrn | VARCHAR(40), default '' | Fake MRN / Medicare id |

### 3.6 `visit` — the chart; the unit of work moving through the 10 steps
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | Shown as "Chart #id" |
| agency_id | FK → agency.id, CASCADE, indexed | |
| patient_id | FK → patient.id, CASCADE | |
| visit_type | VARCHAR(10), default `SOC` | `SOC` / `ROC` / `Recert` / `SCIC`. F2F window check applies to SOC only (R-STEP2-07) |
| soc_date | DATE | Start of care |
| physician_name | VARCHAR(120), default '' | |
| nurse_name | VARCHAR(120), default '' | Required before nurse notes can be submitted |
| branch_id | FK → branch.id, ON DELETE SET NULL, *nullable* | Required in the new-visit form |
| received_at | TIMESTAMP, *nullable* | Set automatically when nurse notes are submitted (= clock start) (R-AUTO-01) |
| coded_by | VARCHAR(120), default '' | Set automatically on coder Approve |
| qa_by | VARCHAR(120), default '' | Set automatically on QA Submit |
| nurse_visit_date | DATE, *nullable* | Defaults to SOC date |
| nurse_notes_draft | TEXT, default '' | Saved draft; does not start the clock (R-STEP1-05) |
| status | VARCHAR(30), default `AWAITING_NURSE_NOTES`, indexed | See §4 |
| round | INTEGER, default 0 | Incremented on each AI processing pass (initial + every hold resolution) |
| recode | BOOLEAN, default false | True when the chart returns to the coder after a hold and a previous coder list exists (Step 7) |
| check_manually | BOOLEAN, default false | AI F2F extraction failed after retry (R-STEP2-06) |
| code_manually | BOOLEAN, default false | AI coding failed after retry (R-STEP3-11) |
| version | INTEGER, default 1 | Optimistic lock: every write bumps it; stale forms are rejected (R-STATE-04) |
| seed_key | VARCHAR(20), default '' | `v1`–`v4` demo visits, `hist` past charts, '' for tester-created |
| created_at | TIMESTAMP | |

Duplicate rule (same agency + patient + visit_type + soc_date) is enforced in the application, not by a unique index (R-STEP1-08).

### 3.7 `document` — physician notes, nurse notes, hold responses
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| agency_id | FK → agency.id, CASCADE, indexed | |
| visit_id | FK → visit.id, CASCADE, indexed | |
| kind | VARCHAR(20) | `physician` / `nurse_note` / `hold_response` |
| source | VARCHAR(10) | `upload` / `paste` / `typed` |
| title | VARCHAR(200), default '' | |
| filename | VARCHAR(200), default '' | Uploads only |
| mime | VARCHAR(60), default `text/plain` | `application/pdf` for uploads (PDF only, ≤ 10 MB) |
| data | BYTEA, *nullable*, deferred load | PDF bytes, stored in Postgres (R-PLAT-03) |
| text | TEXT, default '' | Pasted / typed text (also the seed PDFs' text) |
| hold_id | FK → hold.id, ON DELETE SET NULL, *nullable* | Set for hold responses (R-HOLD-13) |
| uploaded_by | VARCHAR(120), default '' | |
| created_at | TIMESTAMP | Documents are sent to the AI oldest first |

Nurse notes are locked after submit: a `nurse_note` row is created once and never updated (R-STEP1-07).

### 3.8 `ai_run` — log of every AI call (R-AI-07)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| visit_id | FK → visit.id, CASCADE, indexed | |
| round | INTEGER | Matches `visit.round` at the time |
| step | INTEGER | 2 = F2F extraction, 3 = coding |
| provider | VARCHAR(20) | `claude` / `standin` |
| model | VARCHAR(60), default '' | e.g. `claude-opus-5-5` |
| status | VARCHAR(10) | `ok` / `error` |
| attempt | INTEGER, default 1 | 1, or 2 after the automatic retry |
| duration_ms | INTEGER, default 0 | |
| error | TEXT, default '' | Never contains the API key |
| output | JSON, *nullable* | Raw structured output, kept for audit and debugging |
| created_at | TIMESTAMP | |

### 3.9 `check_result` — Step 2 F2F checks (R-STEP2-*)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| visit_id | FK → visit.id, CASCADE, indexed | |
| round | INTEGER | The chart shows the latest round |
| check_code | VARCHAR(5) | `C1`–`C7` |
| name | VARCHAR(100) | e.g. "F2F signed and dated" |
| outcome | VARCHAR(5) | `pass` / `warn` / `stop` |
| message | TEXT, default '' | For `stop`, also becomes the hold item note |
| quote | TEXT, default '' | Supporting excerpt from the document |

### 3.10 `code_set` — a version of the chart's code list
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| visit_id | FK → visit.id, CASCADE, indexed | |
| round | INTEGER | AI round it belongs to |
| source | VARCHAR(10) | `AI` / `CODER` / `QA` |
| created_by | VARCHAR(120), default '' | `AI`, `AI suggestion` (before the coder edits), the coder's or QA's name |
| created_at | TIMESTAMP | |

Lifecycle per round: the AI set is written once and never changed (R-STEP3-13); a `CODER` set starts as a copy of it and is edited by the coder; on Approve a `QA` set is created as a copy of the coder's list and edited by QA. The previous round's `CODER` set is kept, so a re-code can show "your codes before the hold" (R-CODER-08). The final codes are the latest `QA` set, falling back to the latest `CODER` set.

### 3.11 `code_line` — one code in a set
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| code_set_id | FK → code_set.id, CASCADE, indexed | |
| position | INTEGER | 0 = primary |
| icd10 | VARCHAR(10) | Dotted, e.g. `I50.9`, validated against the FY2027 code list |
| description | TEXT, default '' | Official CMS description (not AI wording) |
| evidence | JSON, *nullable* | `[{"source": "physician" \| "nurse" \| "coder", "quote": "…"}]` |
| note | TEXT, default '' | Coder note |
| qa_comment | TEXT, default '' | QA comment for the coder |
| symptom_rating | INTEGER, *nullable* | 0–4, Phase 17 (R-STEP3-15) |
| rating_quote | TEXT, default '' | Phase 17 |

### 3.12 `code_flag` — AI coding flags (R-STEP3-03/04/05)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| visit_id | FK → visit.id, CASCADE, indexed | |
| round | INTEGER | |
| kind | VARCHAR(30) | `nurse_only` (needs physician confirmation) / `invalid_ai_code` (dropped) / `no_nurse_evidence` (info) |
| text | TEXT | Condition name or explanation |
| quote | TEXT, default '' | Nurse's words for `nurse_only` |
| code | VARCHAR(10), default '' | Related code, where applicable |

### 3.13 `hold` — one hold on a chart (R-HOLD-*)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| agency_id | FK → agency.id, CASCADE, indexed | |
| visit_id | FK → visit.id, CASCADE, indexed | At most one `open` hold per visit (enforced in code) |
| source | VARCHAR(10) | `AI` (automatic, Step 2 hard stop) / `CODER` |
| status | VARCHAR(10), default `open` | `open` / `resolved` |
| created_by | VARCHAR(120), default '' | |
| sent_at | TIMESTAMP | Hold age is measured from here |
| resolved_at | TIMESTAMP, *nullable* | |
| resolved_by | VARCHAR(120), default '' | |
| resolution_note | TEXT, default '' | Agency's note |

### 3.14 `hold_item` — what the agency must provide
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| hold_id | FK → hold.id, CASCADE, indexed | |
| reason | VARCHAR(40) | One of `HOLD_REASONS` in `app/models.py` (10 values) |
| note | TEXT | Required for every item (R-HOLD-04) |
| code_ref | VARCHAR(120), default '' | Optional related diagnosis / code |

### 3.15 `qa_review` — Step 8 result (R-QA-*)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| agency_id | FK → agency.id, CASCADE, indexed | |
| visit_id | FK → visit.id, CASCADE, indexed | |
| coder_name | VARCHAR(120), default '' | Coder being scored (= `visit.coded_by`) |
| reviewer | VARCHAR(120), default '' | QA person |
| primary_errors | INTEGER, default 0 | 0 or 1: primary code or its sequencing differs |
| secondary_errors | INTEGER, default 0 | Wrong + missing + extra secondaries (a replacement counts once) |
| score | INTEGER, default 100 | `max(0, 100 − 10 × primary − 2 × secondary)` |
| feedback | TEXT, default '' | Visible to the coder, not the agency |
| created_at | TIMESTAMP | Used for the weekly trend |

### 3.16 `emr_write` — Step 9 attempts (R-EMR-*)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| visit_id | FK → visit.id, CASCADE, indexed | |
| attempt | INTEGER | 1, 2, … |
| status | VARCHAR(10) | `ok` / `error` |
| error | TEXT, default '' | |
| payload | JSON, *nullable* | The codes as sent (simulated EMR) |
| created_at | TIMESTAMP | |

### 3.17 `event` — history / audit trail and clock source (R-HIST-*, R-TAT-08)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| agency_id | FK → agency.id, CASCADE, indexed | |
| visit_id | FK → visit.id, CASCADE, *nullable*, indexed | NULL for sandbox-level events (seeded, reset) |
| at | TIMESTAMP, indexed | |
| actor | VARCHAR(120), default '' | e.g. "DS (Coder)", "AI", "System" |
| actor_role | VARCHAR(10) | `AGENCY` / `CODER` / `QA` / `AI` / `SYSTEM` |
| type | VARCHAR(40) | e.g. `nurse_submitted`, `step2`, `hold_sent`, `approved`, `qa_scored`, `ready_to_bill` |
| summary | TEXT, default '' | Human-readable line shown in History |
| detail | JSON, *nullable* | Structured extras |
| clock | VARCHAR(10), default '' | `start` / `pause` / `resume` / `stop` / '' |

Append-only: rows are never updated or deleted, except when Reset wipes the whole sandbox.

### 3.18 `job` — background work queue (R-AI-04/08)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| agency_id | FK → agency.id, CASCADE, indexed | |
| visit_id | FK → visit.id, CASCADE, indexed | |
| kind | VARCHAR(20) | `ai_process` (Steps 2–3) / `emr_write` (Step 9) |
| status | VARCHAR(10), default `queued`, indexed | `queued` / `running` / `done` / `failed` |
| attempts | INTEGER, default 0 | |
| created_at | TIMESTAMP | |
| locked_at | TIMESTAMP, *nullable* | Running jobs older than 10 minutes are re-queued |
| error | TEXT, default '' | |

## 4. Status machine (`visit.status`)

| From | To | Trigger | Clock event |
|---|---|---|---|
| AWAITING_NURSE_NOTES | PROCESSING | Agency submits nurse notes | `start` |
| PROCESSING | ON_HOLD | Step 2 hard stop (automatic hold) | `pause` |
| PROCESSING | CODER_REVIEW | Step 2 passed / warnings, or AI failed (manual flags) | — |
| CODER_REVIEW | ON_HOLD | Coder places a hold | `pause` |
| CODER_REVIEW | QA_REVIEW | Coder approves | — |
| ON_HOLD | PROCESSING | Agency responds to the hold | `resume` |
| QA_REVIEW | WRITING_TO_EMR | QA submits | — |
| WRITING_TO_EMR | READY_TO_BILL | EMR write succeeds | `stop` |
| WRITING_TO_EMR | EMR_WRITE_FAILED | EMR write fails | — |
| EMR_WRITE_FAILED | WRITING_TO_EMR | Coder or QA retries | — |

Any other transition is rejected (`app/workflow.py`, R-STATE-02/03).

## 5. Derived values (computed, never stored)

| Value | Computed from |
|---|---|
| Turnaround clock (elapsed / remaining / paused / due soon / overdue) | `event` rows with a `clock` value; business hours = Mon–Fri, US Central (`app/tat.py`) |
| Turnaround breakdown (calendar = Nestmed + weekends + on hold) | Same events; the three parts must add up to calendar time |
| Hold age | `hold.sent_at` → now, in business hours |
| Stepper state per step | `visit.status`, `hold` rows and `event` types (`app/views.py`) |
| QA verdict per coder code (correct / changed) | Coder `code_set` vs QA `code_set` |
| Dashboard metrics and weekly QA trend | `visit`, `event`, `hold`, `qa_review` |
| Rule findings (invalid code, unacceptable primary, combination, laterality, Excludes1) | Current code list + bundled reference data in `app/data/` |

## 6. Reference data (files, not tables)

| File | Contents | Source |
|---|---|---|
| `app/data/icd10cm_2027.tsv.gz` | 98,403 codes (74,879 billable): code, description, billable flag, PDGM clinical group (blank = not acceptable as primary) | CMS ICD-10-CM FY2027 + Home Health grouper tables v07.2.26 |
| `app/data/clinical_groups.json` | PDGM clinical group names | Grouper tables |
| `app/data/excludes1.json` | 6,792 Excludes1 rules | CMS FY2027 tabular XML |

Rebuilt by `scripts/build_reference_data.py` from the downloads in `zips/` (not committed).
