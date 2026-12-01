# Demo script (≈ 5 minutes)

Back to [README](README.md) · What and why: [WRITEUP.md](WRITEUP.md) · How it works: [ARCHITECTURE.md](ARCHITECTURE.md)

**Site:** https://nestmed-coding-workflow.onrender.com · **Login:** `ds@nestmed.demo` (or your own account)

## Before the demo (2 minutes)

- [ ] Run `.venv/bin/python scripts/smoke.py` (~1 minute). It wakes the site and checks every login plus one full live
      flow, using the hidden test account only. Expect **17/17 checks passed — ALL GOOD**.
- [ ] Open the site **2–3 minutes early** (free hosting sleeps; first load can take ~1 minute).
- [ ] Log in, open the user menu (top right) → **Reset demo data**.
- [ ] Check **Agency → Visits**: "Action needed (2)" shows Walter Hensley (on hold) and Evelyn Marsh (awaiting nurse notes).
- [ ] Keep a second tab on [WRITEUP.md](WRITEUP.md) for "what we cut / what's next".

## The script

| # | Viewing as | Do | Say |
|---|---|---|---|
| 1 | **Agency** | Show **Visits**: the Action needed tab, then **All visits** (search, filters, branches) | "This replaces the tracker: one list, fixed statuses, the clock computed, not hand-counted." |
| 2 | Agency | Open **Evelyn Marsh** → **Use sample text** → **Submit — visit complete** | "The nurse enters notes in Nestmed. Submitting starts our 48-hour clock." |
| 3 | Agency | Watch **Processing…** (~15–20 s), then the page updates | "Claude is checking the F2F and coding the chart in the background." |
| 4 | **Coder** | Coder queue → **Evelyn**. Point to the stepper, the turnaround card, Step 2 checks, and **I13.0** with evidence quotes | "Claude caught the combination code: blood pressure, heart failure and kidney disease are one code, I13.0. Every code cites its source." |
| 5 | Coder | Search `R26.89`, add it, drag it to the top → red block → click **Make I13.0 primary** → **Approve → QA** | "Medicare won't pay home health with a symptom as the primary. The rule blocks it; the fix is one click." |
| 6 | **Agency** | Open **Walter Hensley** (on hold, clock paused). **Download the signed F2F** → upload it → **Submit response** | "Step 2 put this on hold automatically: the F2F wasn't signed. The agency answers here; the clock resumes." |
| 7 | **Coder** | Open **Ruth Calloway**: the ⚠️ "no secondary diagnoses" warning and **Needs physician confirmation: COPD** | "The nurse mentions COPD; the physician doesn't. We don't code it; the coder can ask the physician with one click." |
| 8 | **QA** | QA queue → **Evelyn**. Remove one code → projected score drops → add feedback → **Submit QA** | "QA reviews 100% of charts. Scores are −10 for a primary error, −2 per secondary, target 98." |
| 9 | QA | The chart turns **Ready to bill**: stepper all green, turnaround breakdown, **History** | "Green light. Every step, who and when, and how the 48 hours were spent." |
| 10 | QA → **Dashboard**, then **Manager** | Tiles, holds by reason, **weekly QA trend** (Tom Alvarez below 98); Manager sees all agencies read-only | "Process metrics from slide 7, including per-coder accuracy, internal only." |
| 11 | — | Close with [WRITEUP.md §4 and §9](WRITEUP.md#4-what-we-cut-and-why) | "What we cut, and what ships next." |

Optional extras if there's time:
- **EMR failure:** before submitting QA, use the "Simulate EMR failure" switch under the chart → failure → **Retry**.
- **Create a visit from scratch:** Agency → **+ New visit**, paste any physician note, then enter nurse notes.
- **Expand a PDF:** ⤢ Expand on any physician document.

## If something goes wrong

| Problem | Do this |
|---|---|
| Site is slow to load | It's waking up; wait ~1 minute and refresh |
| "Processing…" for more than a minute | Refresh. If it's still processing, the AI may be slow; continue the demo with **Ruth Calloway** or **Harold Brennan** (already coded) |
| Chart shows "Check F2F manually" / "Code manually" | The AI call failed twice; this is the designed fallback. Show it, then code by hand with the search |
| Data looks messy from earlier clicks | User menu → **Reset demo data** (only your copy is affected) |
| Someone else needs to try it | They log in with their own email; their copy is separate |

## Likely questions (short answers)

| Question | Answer |
|---|---|
| Is the AI deciding outcomes? | No. Claude extracts facts and suggests codes; rules decide hard stops, warnings and blocks; coders and QA have the final say |
| What codes does it know? | All 74,879 billable ICD-10-CM FY2027 codes, Medicare's PDGM list of acceptable primaries, and the Excludes1 rules, from official CMS files |
| What if Claude is down? | One retry, then the chart goes to the coder flagged for manual work; nothing is lost |
| How is the clock counted? | Monday–Friday business hours, US Central, paused during holds, stopped at ready to bill, computed from the history |
| Can agencies see each other's data? | No. Every chart is scoped to its agency; only Nestmed's Manager view sees across agencies, read-only |
| Who sees QA scores? | Coders see feedback on their charts; per-coder scores are internal (QA / Manager). Whether agencies see coder names is an open question (Q30) |
