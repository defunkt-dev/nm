# Nestmed Coding Workflow (MVP)

Internal workflow software for Nestmed's AI-assisted home health coding service: the 10-step pipeline from the
services deck (slide 8), from a nurse's visit notes to codes that are **ready to bill**.

**Live demo:** https://nestmed-coding-workflow.onrender.com (fictional data only; logins below)

```
Agency creates visit → nurse notes → AI checks F2F (Step 2) → AI codes (Step 3) → coder reviews (Step 4)
   → hold to agency if documents are missing (Steps 5–7) → QA audits (Step 8) → EMR write-back (Step 9) → ready to bill (Step 10)
```

## Documentation

| Doc | What's in it |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | System and component diagrams, background worker and job queue, AI layer, rules engine, turnaround clock, security, deployment, testing, production limits |
| [DATA_MODEL.md](DATA_MODEL.md) | Every table and field, relationships diagram, status machine, derived values |
| [requirements.md](requirements.md) | All requirements (with IDs) and every decision taken (§17) |
| [plan.md](plan.md) | Build plan, phases and status |
| [WRITEUP.md](WRITEUP.md) | What we built, what we cut and why, open questions, what ships next |
| [DEMO.md](DEMO.md) | 5-minute demo script and pre-demo checklist |
| [.env.example](.env.example) | Environment variables to fill in |
| [render.yaml](render.yaml) | Render deployment blueprint |

## What it does

- **Agency:** create visits (patient, branch, physician note as PDF or text), enter nurse notes, answer holds.
- **AI (Claude Opus 5.5):** extracts F2F facts and suggests ICD-10-CM codes with verbatim evidence; never decides
  outcomes. Deterministic rules decide hard stops, warnings and blocks. See [ARCHITECTURE.md §6–7](ARCHITECTURE.md#6-ai-layer).
- **Coder:** edits, reorders, searches all 74,879 FY2027 billable codes, sees live rule checks (Medicare-unacceptable
  primary, combination codes, laterality, Excludes1), approves or places a hold.
- **QA:** audits 100% of charts, fixes codes, scored −10 per primary / −2 per secondary error, gives feedback.
- **Everyone:** 10-step stepper, turnaround clock (48 business hours, paused during holds) with a computed breakdown,
  full history, dashboard with a weekly QA trend; Manager sees all agencies read-only.
- **Private copies:** each tester has their own agency with 4 demo visits and 18 past charts, and can reset it.

## Logins

| Person | Email | Password |
|---|---|---|
| Mo | `mo@nestmed.demo` | shared separately |
| Kit | `kit@nestmed.demo` | shared separately |
| Barak | `barak@nestmed.demo` | shared separately |
| Osama | `osama@nestmed.demo` | shared separately |
| DS | `ds@nestmed.demo` | shared separately |

Switch roles with **Viewing as** (Agency / Coder / QA / Manager). Reset your copy from the user menu (top right).
The demo walkthrough is in [DEMO.md](DEMO.md).

## Run locally

Requires Python 3.13+ (developed on 3.15).

```bash
cd nm
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # fill in the values (see below)
.venv/bin/uvicorn app.main:app --reload --port 8000
# open http://localhost:8000
```

- Locally the app uses **SQLite** (`local.db`) even if `.env` has the Neon URL. Set `USE_REMOTE_DB=1` to use Neon.
- Without `ANTHROPIC_API_KEY` (or with `AI_PROVIDER=standin`) the deterministic **stand-in AI** is used.
- First start creates the schema and demo data automatically; delete `local.db` for a clean slate.

### Environment variables

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Neon Postgres pooled connection string (used on Render, or locally with `USE_REMOTE_DB=1`) |
| `ANTHROPIC_API_KEY` | Claude API key |
| `ANTHROPIC_MODEL` | Optional, default `claude-opus-5-5` |
| `AI_PROVIDER` | Optional: `claude` (default when a key is set) or `standin` |
| `SESSION_SECRET` | Signs the login cookie |
| `PASSWORD_MO`, `PASSWORD_KIT`, `PASSWORD_BARAK`, `PASSWORD_OSAMA`, `PASSWORD_DS` | Demo passwords |
| `USE_REMOTE_DB` | Optional, `1` = use `DATABASE_URL` locally |
| `DISABLE_WORKER` | Optional, `1` = don't start the background worker (tests) |
| `PASSWORD_E2E` | Optional: creates the hidden test account `e2e@nestmed.demo` used by `scripts/smoke.py` |

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt                   # test tools (Playwright etc.)
.venv/bin/python -m playwright install chromium                 # browser for the real-browser tests
(cd tests/js && npm ci)                                         # jsdom for the browser-level tests
.venv/bin/python -m pytest -q                                   # all 300 tests (~4 min)
.venv/bin/python -m pytest tests/e2e --headed                   # watch the real-browser tests in Chrome
.venv/bin/python -m pytest --cov=app --cov-branch --cov-report=term-missing  # coverage (100% lines + branches)
.venv/bin/python scripts/eval_claude.py --runs 3                # real Claude on the demo cases (costs cents)
.venv/bin/python scripts/eval_claude.py --holds --runs 3        # real Claude on every hold / failure case
.venv/bin/python scripts/mutate.py                              # mutation testing of the core logic (~5 min)
```

**Live-site smoke test** (run before a demo or after a deploy; ~1 minute, real Claude, a few cents):

```bash
.venv/bin/python scripts/smoke.py                 # wakes the site, checks all logins, runs one full live flow
.venv/bin/python scripts/smoke.py --skip-flow     # logins and pages only, no AI calls
```

It changes data only in the hidden test account `e2e@nestmed.demo` (needs `PASSWORD_E2E` in `.env` and on Render),
which it resets before and after. That account isn't shown in the Manager view or on the login page.

**Nightly:** [a second workflow](.github/workflows/nightly.yml) runs the real-Claude checks and the live smoke test
every night (and on demand from the Actions tab). It needs two repository secrets, `ANTHROPIC_API_KEY` and
`PASSWORD_E2E`, and costs a few cents a night. It's separate from CI so Claude's run-to-run variation never blocks a deploy.

**CI:** [GitHub Actions](.github/workflows/ci.yml) runs every test, including the real-browser suite in headless
Chromium, on each push to `main`, and fails if line/branch coverage drops below 100% or any requirement in
[requirements.md](requirements.md) has no test ([tests/traceability.py](tests/traceability.py)). No secrets: tests use a throwaway database, the stand-in AI and test-only passwords.
On failure, Playwright traces and screenshots are attached to the run.

What each layer covers: [ARCHITECTURE.md §13](ARCHITECTURE.md#13-testing).

## Deploy (Render + Neon)

1. Neon: create a project (Postgres only), copy the **pooled** connection string.
2. Render: **New → Blueprint** → this repo. [render.yaml](render.yaml) defines the service (Virginia, free plan, health
   check `/healthz`). Enter the secrets: `DATABASE_URL`, `ANTHROPIC_API_KEY`, the five passwords (`SESSION_SECRET` is generated).
3. Every push to `main` redeploys. Data lives in Neon and survives deploys.
4. Free plan sleeps after ~15 min idle: open the site a couple of minutes before a demo.

Details: [ARCHITECTURE.md §12](ARCHITECTURE.md#12-deployment).

## Reference data

`app/data/` holds the official CMS ICD-10-CM FY2027 code list, the Home Health PDGM clinical groups (which codes may be
a primary diagnosis) and the Excludes1 rules. Rebuild from the CMS downloads in `zips/` (not committed):

```bash
.venv/bin/python scripts/build_reference_data.py
```

Details: [ARCHITECTURE.md §11](ARCHITECTURE.md#11-reference-data-pipeline).

## Repository layout

```
app/
  main.py config.py db.py models.py auth.py workflow.py pipeline.py tat.py views.py codes_ref.py pdfutil.py templating.py
  ai/        base.py (interface) claude.py standin.py jobs.py (queue + worker)
  rules/     step2.py (F2F C1–C7) codes.py (code checks) qa.py (scoring)
  routes/    web.py (all pages and actions)
  seed/      content.py (demo visits) history.py (past charts) seed.py (seed/reset) precomputed.json
  templates/ static/ (app.js, app.css)  data/ (reference data)
scripts/     build_reference_data.py eval_claude.py
tests/       unit, flow, security, worker, provider, metrics, browser (tests/js)
render.yaml  requirements.txt  .env.example
```
