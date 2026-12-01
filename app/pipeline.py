"""Steps 2-3 processing (and re-processing after a hold) + Step 9 EMR write.

Split into: gather inputs -> call provider (slow, outside DB session) -> apply results (DB).
`apply_results` is also used by seeding with precomputed outputs (R-SEED-04).
"""
from __future__ import annotations

import time
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.ai.base import AIError, DocInput, Provider
from app.codes_ref import dot, lookup
from app.models import (CheckResult, CodeFlag, CodeLine, CodeSet, Document, EMRWrite, Hold, HoldItem,
                        AIRun, Status, Visit, utcnow)
from app.rules import step2
from app.workflow import AI, SYSTEM, Actor, log, transition


# ---------------------------------------------------------------- inputs
def gather_inputs(s: Session, visit: Visit) -> tuple[list[DocInput], str]:
    docs = s.scalars(select(Document).where(Document.visit_id == visit.id).order_by(Document.created_at, Document.id)).all()
    inputs, nurse = [], ""
    for d in docs:
        if d.kind == "nurse_note":
            nurse = d.text
            continue
        data = d.data if d.mime == "application/pdf" else None
        inputs.append(DocInput(kind=d.kind, title=d.title or d.filename or d.kind, mime=d.mime, text=d.text, data=data))
    return inputs, nurse


def check_f2f_shape(out) -> None:
    """R-AI-02: structured output must have the expected fields and types before it is used."""
    if not isinstance(out, dict):
        raise AIError("F2F output is not an object")
    for key in ("readable", "signed", "home_care_recommended"):
        if not isinstance(out.get(key), bool):
            raise AIError(f"F2F output field {key!r} missing or not true/false")
    if not isinstance(out.get("secondary_diagnoses"), list):
        raise AIError("F2F output field 'secondary_diagnoses' missing or not a list")
    if not (out.get("primary_diagnosis") is None or isinstance(out.get("primary_diagnosis"), str)):
        raise AIError("F2F output field 'primary_diagnosis' has the wrong type")


def check_codes_shape(out) -> None:
    if not isinstance(out, dict) or not isinstance(out.get("codes"), list):
        raise AIError("coding output has no 'codes' list")
    for c in out["codes"]:
        if not isinstance(c, dict) or not isinstance(c.get("code"), str) or not isinstance(c.get("evidence"), list):
            raise AIError("coding output has a code without a 'code' string or 'evidence' list")
    if not isinstance(out.get("nurse_only_conditions", []), list):
        raise AIError("coding output 'nurse_only_conditions' is not a list")


def _call(fn, *args, check, retries: int = 1):
    """One automatic retry (R-AI-05); output that fails `check` counts as a failed attempt (R-AI-02).
    Returns (result|None, error, attempts, ms)."""
    err = ""
    for attempt in range(1, retries + 2):
        if attempt > 1 and config.AI_RETRY_DELAY_SECONDS:
            time.sleep(config.AI_RETRY_DELAY_SECONDS)       # brief pause (rate limits, transient errors)
        t0 = time.monotonic()
        try:
            out = fn(*args)
            check(out)
            return out, "", attempt, int((time.monotonic() - t0) * 1000)
        except Exception as e:  # provider errors, timeouts, invalid output
            err = f"{type(e).__name__}: {e}"[:2000]
    return None, err, retries + 1, 0


def run_ai(provider: Provider, docs: list[DocInput], nurse: str, soc_date: date, visit_type: str) -> dict:
    """Slow part: no DB access. Returns a results bundle for apply_results."""
    physician_docs = [d for d in docs if d.kind in ("physician", "hold_response")]
    bundle: dict = {"provider": provider.name, "model": provider.model, "step2": None, "step3": None,
                    "step2_error": "", "step3_error": "", "step2_attempts": 0, "step3_attempts": 0,
                    "step2_ms": 0, "step3_ms": 0, "has_physician_doc": bool(physician_docs),
                    "doc_titles": [d.title for d in physician_docs]}       # "Document N" = doc_titles[N-1]
    if physician_docs:
        out, err, att, ms = _call(provider.extract_f2f, physician_docs, soc_date.isoformat(), visit_type, check=check_f2f_shape)
        bundle.update(step2=out, step2_error=err, step2_attempts=att, step2_ms=ms)
    # Step 3 runs unless Step 2 produced hard stops (decided later); compute it now if we can to save time.
    checks = step2.run_checks(bundle["step2"], bundle["has_physician_doc"], soc_date, visit_type) if bundle["step2"] or not physician_docs else []
    if any(c.outcome == "stop" for c in checks):
        return bundle
    extraction = bundle["step2"] or {}
    out, err, att, ms = _call(provider.suggest_codes, physician_docs, nurse, extraction, check=check_codes_shape)
    bundle.update(step3=out, step3_error=err, step3_attempts=att, step3_ms=ms)
    return bundle


# ---------------------------------------------------------------- apply
def _validate_step3(out: dict | None) -> dict | None:
    if not isinstance(out, dict) or not isinstance(out.get("codes"), list):
        return None
    return out


def apply_results(s: Session, visit: Visit, bundle: dict, now=None) -> None:
    """Write Step 2/3 results for a new round and move the chart on. Visit must be PROCESSING."""
    now = now or utcnow()
    visit.round += 1
    rnd = visit.round
    visit.check_manually = False
    visit.code_manually = False

    for step in (2, 3):
        out = bundle.get(f"step{step}")
        err = bundle.get(f"step{step}_error", "")
        if out is None and not err:
            continue
        s.add(AIRun(visit_id=visit.id, round=rnd, step=step, provider=bundle.get("provider", ""),
                    model=bundle.get("model", ""), status="ok" if out is not None else "error",
                    attempt=bundle.get(f"step{step}_attempts", 1), duration_ms=bundle.get(f"step{step}_ms", 0),
                    error=err, output=out, created_at=now))

    # ---- Step 2
    ex = bundle.get("step2")
    if bundle.get("has_physician_doc") and ex is None:
        # AI failed twice -> coder checks F2F manually (R-STEP2-06)
        visit.check_manually = True
        log(s, visit, AI, "ai_failed", "F2F validation failed after retry — flagged for manual F2F check.",
            {"error": bundle.get("step2_error", "")}, at=now)
        checks = []
    else:
        checks = step2.run_checks(ex, bundle.get("has_physician_doc", False), visit.soc_date, visit.visit_type)
    doc_field = {"C3": "primary_doc", "C4": "home_care_doc", "C5": "signature_doc", "C6": "f2f_doc"}
    for c in checks:
        document = doc_title(bundle, (ex or {}).get(doc_field.get(c.code, ""))) if c.quote else ""
        s.add(CheckResult(visit_id=visit.id, round=rnd, check_code=c.code, name=c.name, outcome=c.outcome,
                          message=c.message, quote=c.quote, document=document))
    stops = [c for c in checks if c.outcome == "stop"]
    warns = [c for c in checks if c.outcome == "warn"]
    if checks:
        summary = (f"F2F validation: {len(stops)} hard stop(s)" if stops else
                   f"F2F validation passed" + (f" with {len(warns)} warning(s)" if warns else ""))
        log(s, visit, AI, "step2", summary + ".", {"checks": [(c.code, c.outcome) for c in checks]}, at=now)

    if stops:
        transition(s, visit, Status.ON_HOLD)
        hold = Hold(agency_id=visit.agency_id, visit_id=visit.id, source="AI", created_by="AI", sent_at=now)
        hold.items = [HoldItem(reason=c.hold_reason, note=c.message) for c in stops]
        s.add(hold)
        s.flush()
        log(s, visit, AI, "hold_sent",
            f"Hold sent to agency automatically ({len(stops)} item{'s' if len(stops) > 1 else ''}).",
            {"hold_id": hold.id, "items": [c.hold_reason for c in stops]}, clock="pause", at=now)
        return

    # ---- Step 3
    out = _validate_step3(bundle.get("step3"))
    prev_coder = s.scalars(select(CodeSet).where(CodeSet.visit_id == visit.id, CodeSet.source == "CODER")
                           .order_by(CodeSet.round.desc())).first()
    ai_set = CodeSet(visit_id=visit.id, round=rnd, source="AI", created_by="AI", created_at=now)
    if out is None:
        visit.code_manually = True
        log(s, visit, AI, "ai_failed", "AI coding failed after retry — flagged for manual coding.",
            {"error": bundle.get("step3_error", "")}, at=now)
        ai_set.lines = []
    else:
        lines, seen = [], set()
        for c in out.get("codes", []):
            raw = str(c.get("code", "")).strip()
            info = lookup(raw)
            if info is None:
                s.add(CodeFlag(visit_id=visit.id, round=rnd, kind="invalid_ai_code", code=dot(raw),
                               text=f"AI suggested {dot(raw)} for \"{c.get('diagnosis', '')}\" — not a valid billable "
                                    f"FY2027 code, so it was dropped.", quote=""))
                continue
            if info.code in seen:
                continue
            seen.add(info.code)
            ev = [{"source": e.get("source"), "quote": e["quote"],
                   "document": "Nurse visit notes" if e.get("source") == "nurse" else doc_title(bundle, e.get("document"))}
                  for e in (c.get("evidence") or []) if isinstance(e, dict) and e.get("quote")]
            if not any(e.get("source") == "physician" for e in ev):
                # R-STEP3-02: only physician-confirmed diagnoses are coded. Enforced here, not just in the prompt.
                nurse_q = next((e["quote"] for e in ev if e.get("source") == "nurse"), "")
                s.add(CodeFlag(visit_id=visit.id, round=rnd, kind="nurse_only", code=info.dotted,
                               text=f"{info.description} ({info.dotted})", quote=nurse_q))
                seen.discard(info.code)
                continue
            if not any(e.get("source") == "nurse" for e in ev):
                s.add(CodeFlag(visit_id=visit.id, round=rnd, kind="no_nurse_evidence", code=info.dotted,
                               text=f"{info.dotted}: no supporting evidence in the nurse notes (physician-confirmed).",
                               quote=""))
            rating = c.get("symptom_rating")
            lines.append(CodeLine(position=len(lines), icd10=info.dotted, description=info.description,
                                  evidence=ev, symptom_rating=rating if isinstance(rating, int) else None,
                                  rating_quote=c.get("rating_quote") or ""))
            if len(lines) >= config.MAX_CODES:
                break
        ai_set.lines = lines
        for n in out.get("nurse_only_conditions", []) or []:
            if isinstance(n, dict) and n.get("condition"):
                s.add(CodeFlag(visit_id=visit.id, round=rnd, kind="nurse_only", text=n["condition"],
                               quote=n.get("quote", "")))
        log(s, visit, AI, "step3", f"AI suggested {len(lines)} code(s).",
            {"codes": [l.icd10 for l in lines]}, at=now)
    s.add(ai_set)
    coder_set = CodeSet(visit_id=visit.id, round=rnd, source="CODER", created_by="AI suggestion", created_at=now)
    coder_set.lines = [CodeLine(position=l.position, icd10=l.icd10, description=l.description, evidence=l.evidence,
                                symptom_rating=l.symptom_rating, rating_quote=l.rating_quote) for l in ai_set.lines]
    s.add(coder_set)
    had_hold = s.scalar(select(Hold.id).where(Hold.visit_id == visit.id).limit(1)) is not None
    visit.recode = prev_coder is not None or had_hold      # back from any hold → Re-code (R-HOLD-12)
    transition(s, visit, Status.CODER_REVIEW)
    log(s, visit, SYSTEM, "to_coder", "Ready for coder review" + (" (re-code)." if visit.recode else "."), at=now)


# ---------------------------------------------------------------- EMR (simulated, R-EMR-*)
def final_code_set(s: Session, visit: Visit) -> CodeSet | None:
    for src in ("QA", "CODER"):
        cs = s.scalars(select(CodeSet).where(CodeSet.visit_id == visit.id, CodeSet.source == src)
                       .order_by(CodeSet.round.desc(), CodeSet.id.desc())).first()
        if cs:
            return cs
    return None


def emr_write(s: Session, visit: Visit, simulate_failure: bool) -> None:
    attempt = len(s.scalars(select(EMRWrite.id).where(EMRWrite.visit_id == visit.id)).all()) + 1
    cs = final_code_set(s, visit)
    payload = {
        "visit_id": visit.id, "patient": visit.patient.name, "mrn": visit.patient.mrn,
        "visit_type": visit.visit_type, "soc_date": visit.soc_date.isoformat(),
        "codes": [{"position": l.position + 1, "role": "primary" if l.position == 0 else "secondary",
                   "icd10": l.icd10, "description": l.description,
                   "symptom_rating": l.symptom_rating} for l in (cs.lines if cs else [])],
    }
    if simulate_failure:
        err = "EMR rejected the update: connection timed out (simulated)."
        s.add(EMRWrite(visit_id=visit.id, attempt=attempt, status="error", error=err, payload=payload))
        transition(s, visit, Status.EMR_WRITE_FAILED)
        log(s, visit, SYSTEM, "emr_failed", f"EMR write failed (attempt {attempt}): {err}")
        return
    s.add(EMRWrite(visit_id=visit.id, attempt=attempt, status="ok", payload=payload))
    log(s, visit, SYSTEM, "emr_written", f"Codes written to EMR (attempt {attempt}).")
    transition(s, visit, Status.READY_TO_BILL)
    log(s, visit, SYSTEM, "ready_to_bill", "Green light — ready to bill.", clock="stop")



def doc_title(bundle: dict, n) -> str:
    """Resolve the AI's "Document N" reference to the document's title ("" if unknown)."""
    titles = bundle.get("doc_titles") or []
    return titles[n - 1] if isinstance(n, int) and 1 <= n <= len(titles) else ""
