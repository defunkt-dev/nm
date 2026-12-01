"""Past, completed charts per sandbox so lists, filters and trends look like a working operation (R-SEED-05).

Deterministic per agency (seeded RNG). No AI calls: code sets are written directly.
All patients and staff are fictional.
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app import config
from app.codes_ref import lookup
from app.models import (CheckResult, CodeLine, CodeSet, Document, EMRWrite, Event, Hold, HoldItem, Patient, QAReview,
                        Status, Visit)
from app.workflow import AI, SYSTEM, Actor

AGENCY_NAMES = {
    "mo": "Sunrise Home Health",
    "kit": "Magnolia Home Care",
    "barak": "Riverbend Home Health",
    "osama": "Bluebonnet Home Health",
    "ds": "Cedar Valley Home Care",
    "e2e": "E2E Test Agency (automated)",
}

BRANCHES = [
    ("Birmingham East", "Tanya Brooks", "(205) 555-0142"),
    ("Huntsville", "Marcus Webb", "(256) 555-0178"),
    ("Mobile", "Denise Carter", "(251) 555-0119"),
]

CODERS = ["Maya Chen", "Tom Alvarez", "Nina Patel"]
QA_STAFF = ["Rosa Diaz", "Grant Holloway"]
NURSES = ["Amy Lindqvist, RN", "Jordan Pike, RN", "Kelsey Moran, RN", "Luis Ortega, RN"]
PHYSICIANS = ["Elena Ruiz, MD", "Samuel Achebe, MD", "Marcus Feld, MD", "Hannah Osei, MD"]

FIRST = ["Agnes", "Bernard", "Clara", "Dale", "Edith", "Frank", "Gloria", "Howard", "Irene", "Jerome", "Louise",
         "Martin", "Norma", "Oscar", "Pauline", "Raymond", "Shirley", "Vernon", "Wanda", "Lloyd", "Marjorie", "Eugene"]
LAST = ["Abbott", "Barlow", "Crane", "Dunlap", "Ellison", "Fairchild", "Gaines", "Holt", "Ingram", "Jessup",
        "Kemper", "Lowry", "Mercer", "Nolan", "Pruett", "Quinlan", "Rowe", "Sutter", "Tidwell", "Vance", "Whitaker"]

# (primary dx text, [codes in correct order]) — all valid FY2027 codes, primaries acceptable
CASES = [
    ("Chronic diastolic heart failure with hypertension", ["I11.0", "I50.32", "E78.5"]),
    ("COPD with acute exacerbation", ["J44.1", "I10", "E11.9"]),
    ("Type 2 diabetes with diabetic polyneuropathy", ["E11.42", "I10", "Z79.4"]),
    ("Stage 3 pressure ulcer of sacral region", ["L89.153", "E11.9", "I48.91"]),
    ("Aftercare following right knee replacement", ["Z47.1", "Z96.651", "I10"]),
    ("Hemiplegia following cerebral infarction, right dominant side", ["I69.351", "I10", "E78.5"]),
    ("Hypertensive heart and chronic kidney disease with heart failure", ["I13.0", "I50.22", "N18.31"]),
    ("Type 2 diabetes with diabetic chronic kidney disease", ["E11.22", "N18.30", "Z79.4", "I10"]),
    ("Pneumonia, unspecified organism", ["J18.9", "J44.9", "I48.91"]),
    ("Parkinson's disease", ["G20.A1", "I10", "F32.A"]),
]
HOLD_REASONS = [("F2F_NOT_SIGNED", "The face-to-face documentation is not signed. Please send a signed and dated copy."),
                ("NURSE_DOC_INCOMPLETE", "Wound measurements (length, width, depth) are missing from the SOC visit note."),
                ("DX_CLARIFICATION", "Please clarify whether the history of DVT is active or historical.")]


def _utc(local_dt: datetime) -> datetime:
    return local_dt.replace(tzinfo=config.TZ).astimezone(timezone.utc).replace(tzinfo=None)


def _business_add(start: datetime, hours: float) -> datetime:
    """Add business hours (Mon-Fri CT) to a naive-UTC datetime, in 15-minute steps."""
    t, remaining = start, hours * 3600
    while remaining > 0:
        local = t.replace(tzinfo=timezone.utc).astimezone(config.TZ)
        t += timedelta(minutes=15)
        if local.weekday() < 5:
            remaining -= 900
    return t


def _lines(codes: list[str]) -> list[CodeLine]:
    out = []
    for i, c in enumerate(codes):
        info = lookup(c)
        out.append(CodeLine(position=i, icd10=info.dotted if info else c, description=info.description if info else c,
                            evidence=[{"source": "physician", "document": "Physician order & F2F",
                                       "quote": info.description if info else c}]))
    return out


def seed_history(s: Session, agency_id: int, branch_ids: list[int], now: datetime, count: int = 18) -> None:
    rng = random.Random(agency_id * 7919)
    today_local = now.replace(tzinfo=timezone.utc).astimezone(config.TZ)
    names = set()
    for n in range(count):
        while True:
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            if name not in names:
                names.add(name)
                break
        days_ago = rng.randint(4, 30)  # keep every audit inside the 6-week trend window
        recv_local = (today_local - timedelta(days=days_ago)).replace(hour=rng.randint(8, 16), minute=rng.choice([0, 15, 30, 45]),
                                                                       second=0, microsecond=0)
        while recv_local.weekday() >= 5:
            recv_local -= timedelta(days=1)
        received = _utc(recv_local.replace(tzinfo=None))
        soc = recv_local.date() - timedelta(days=rng.randint(0, 2))
        dx, correct = rng.choice(CASES)
        coder = rng.choices(CODERS, weights=[4, 3, 4])[0]
        qa_by = rng.choice(QA_STAFF)
        branch_id = rng.choice(branch_ids)
        had_hold = rng.random() < 0.28
        tat_hours = rng.uniform(14, 46) if rng.random() < 0.85 else rng.uniform(49, 62)

        patient = Patient(agency_id=agency_id, name=name, dob=date(rng.randint(1935, 1956), rng.randint(1, 12), rng.randint(1, 28)),
                          mrn=f"MRN-{20000 + agency_id * 100 + n}")
        s.add(patient)
        s.flush()
        v = Visit(agency_id=agency_id, patient_id=patient.id, visit_type=rng.choices(["SOC", "ROC", "Recert"], [6, 2, 2])[0],
                  soc_date=soc, physician_name=rng.choice(PHYSICIANS), nurse_name=rng.choice(NURSES),
                  nurse_visit_date=soc, branch_id=branch_id, received_at=received, coded_by=coder, qa_by=qa_by,
                  status=Status.READY_TO_BILL, round=1, seed_key="hist", created_at=received - timedelta(hours=4))
        s.add(v)
        s.flush()
        s.add(Document(agency_id=agency_id, visit_id=v.id, kind="physician", source="paste", title="Physician order & F2F",
                       text=f"Primary diagnosis: {dx}\n(historical demo chart)", uploaded_by="Agency staff",
                       created_at=v.created_at))
        s.add(Document(agency_id=agency_id, visit_id=v.id, kind="nurse_note", source="typed", title="Nurse visit notes",
                       text=f"SOC visit completed. Assessment consistent with {dx.lower()}.", uploaded_by=v.nurse_name,
                       created_at=received))
        for code, name_ in [("C1", "Physician note present"), ("C2", "Physician note readable"), ("C3", "Primary diagnosis present"),
                            ("C4", "Home-based care recommended"), ("C5", "F2F signed and dated"),
                            ("C6", "F2F within 90 days before / 30 days after SOC"), ("C7", "Secondary diagnoses present")]:
            s.add(CheckResult(visit_id=v.id, round=1, check_code=code, name=name_, outcome="pass", message="Passed."))

        # coder accuracy: mostly right, Tom slips on secondaries more often (shows up in the trend)
        coder_codes = list(correct)
        p_err = 0.04
        s_err = 0.35 if coder == "Tom Alvarez" else 0.12
        if rng.random() < s_err and len(coder_codes) > 2:
            coder_codes.pop()                          # missed comorbidity
        if rng.random() < p_err:
            coder_codes[0], coder_codes[1] = coder_codes[1], coder_codes[0]   # sequencing error
        ai_codes = list(coder_codes) if rng.random() < 0.6 else list(correct[:-1] or correct)
        from app.rules import qa as qa_rules
        pe, se = qa_rules.count_errors(coder_codes, correct)
        score = qa_rules.score(pe, se)

        events: list[Event] = []
        def ev(at, actor, typ, summary, clock=""):
            events.append(Event(agency_id=agency_id, visit_id=v.id, at=at, actor=actor.label if isinstance(actor, Actor) else actor,
                                actor_role=actor.role if isinstance(actor, Actor) else "SYSTEM", type=typ, summary=summary, clock=clock))
        agency_actor = Actor("Agency staff", "AGENCY")
        ev(v.created_at, agency_actor, "visit_created", f"Visit created ({v.visit_type}).")
        ev(received, Actor(v.nurse_name, "AGENCY"), "nurse_submitted", "Nurse notes submitted — visit complete.", "start")
        t = received + timedelta(minutes=2)
        ev(t, AI, "step2", "F2F validation passed.")
        ev(t, AI, "step3", f"AI suggested {len(ai_codes)} code(s).")
        worked = 0.0
        if had_hold:
            r_code, r_note = rng.choice(HOLD_REASONS)
            hold_at = _business_add(t, rng.uniform(2, 10))
            worked += rng.uniform(2, 10)
            resolved = _business_add(hold_at, rng.uniform(6, 40))
            h = Hold(agency_id=agency_id, visit_id=v.id, source="CODER", status="resolved", created_by=coder,
                     sent_at=hold_at, resolved_at=resolved, resolved_by="Agency staff", resolution_note="Sent.")
            h.items = [HoldItem(reason=r_code, note=r_note)]
            s.add(h)
            ev(hold_at, Actor(coder, "CODER"), "hold_sent", "Hold sent to agency (1 item).", "pause")
            ev(resolved, agency_actor, "hold_resolved", "Agency responded to hold.", "resume")
            t = resolved
        remaining = max(tat_hours - worked, 4)
        approved = _business_add(t, remaining * 0.55)
        qa_done = _business_add(t, remaining)
        ev(approved, Actor(coder, "CODER"), "approved", f"Coder approved {len(coder_codes)} code(s) → QA.")
        ev(qa_done, Actor(qa_by, "QA"), "qa_scored", f"QA score {score} ({pe} primary, {se} secondary error(s)).")
        ev(qa_done, Actor(qa_by, "QA"), "qa_done", "QA complete — writing codes to EMR.")
        done = qa_done + timedelta(seconds=20)
        ev(done, SYSTEM, "emr_written", "Codes written to EMR (attempt 1).")
        ev(done, SYSTEM, "ready_to_bill", "Green light — ready to bill.", "stop")
        s.add_all(events)

        for src, codes, by, at in [("AI", ai_codes, "AI", received), ("CODER", coder_codes, coder, approved),
                                   ("QA", correct, qa_by, qa_done)]:
            cs = CodeSet(visit_id=v.id, round=1, source=src, created_by=by, created_at=at)
            cs.lines = _lines(codes)
            s.add(cs)
        s.add(QAReview(agency_id=agency_id, visit_id=v.id, coder_name=coder, reviewer=qa_by, primary_errors=pe,
                       secondary_errors=se, score=score, created_at=qa_done))
        s.add(EMRWrite(visit_id=v.id, attempt=1, status="ok", payload={"codes": correct}, created_at=done))
