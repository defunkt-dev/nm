"""Step 2 F2F checks C1-C7 (R-STEP2-01..09). AI extracts; these rules decide."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass
class Check:
    code: str
    name: str
    outcome: str        # pass / warn / stop
    message: str
    quote: str = ""
    hold_reason: str = ""   # set when outcome == stop


def _d(s) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def fmt(d: date | None) -> str:
    return d.strftime("%m/%d/%Y") if d else "?"


def run_checks(ex: dict | None, has_physician_doc: bool, soc_date: date, visit_type: str) -> list[Check]:
    checks: list[Check] = []
    if not has_physician_doc:
        checks.append(Check("C1", "Physician note present", "stop",
            "No physician note has been uploaded for this visit. Please upload the physician's note / F2F documentation.",
            hold_reason="PHYSICIAN_NOTE_MISSING"))
        return checks
    checks.append(Check("C1", "Physician note present", "pass", "Physician documentation received."))
    if not ex or not ex.get("readable"):
        checks.append(Check("C2", "Physician note readable", "stop",
            "The physician documentation could not be read (blank, scanned illegibly, or not a clinical note). "
            "Please upload a legible copy.", hold_reason="DOCUMENT_UNREADABLE"))
        return checks
    checks.append(Check("C2", "Physician note readable", "pass", "Document read successfully."))

    if ex.get("primary_diagnosis"):
        checks.append(Check("C3", "Primary diagnosis present", "pass",
            f"Primary diagnosis: {ex['primary_diagnosis']}", ex.get("primary_quote", "")))
    else:
        checks.append(Check("C3", "Primary diagnosis present", "stop",
            "The physician documentation does not state a primary diagnosis for home health. "
            "Please obtain physician documentation of the primary diagnosis.", hold_reason="PRIMARY_DX_MISSING"))

    if ex.get("home_care_recommended"):
        checks.append(Check("C4", "Home-based care recommended", "pass",
            "Physician recommends home health care.", ex.get("home_care_quote", "")))
    else:
        checks.append(Check("C4", "Home-based care recommended", "stop",
            "The physician documentation does not recommend or order home-based care. "
            "Please obtain physician documentation recommending home health services.",
            hold_reason="HOME_CARE_NOT_RECOMMENDED"))

    sig = _d(ex.get("signature_date"))
    if ex.get("signed") and sig:
        checks.append(Check("C5", "F2F signed and dated", "pass",
            f"Signed {fmt(sig)}" + (f" by {ex['practitioner']}" if ex.get("practitioner") else "") + ".",
            ex.get("signature_quote", "")))
    else:
        what = "is not signed" if not ex.get("signed") else "is signed but not dated"
        checks.append(Check("C5", "F2F signed and dated", "stop",
            f"The face-to-face documentation {what}. Please send a copy signed and dated by the physician.",
            ex.get("signature_quote", ""), hold_reason="F2F_NOT_SIGNED"))

    f2f = _d(ex.get("f2f_date"))
    if visit_type == "SOC":
        if not f2f:
            checks.append(Check("C6", "F2F within 90 days before / 30 days after SOC", "stop",
                f"No face-to-face encounter date was found. SOC is {fmt(soc_date)}; the F2F must fall between "
                f"{fmt(_shift(soc_date, -90))} and {fmt(_shift(soc_date, 30))}. Please provide the dated F2F encounter.",
                hold_reason="F2F_OUT_OF_WINDOW"))
        else:
            delta = (f2f - soc_date).days
            if -90 <= delta <= 30:
                checks.append(Check("C6", "F2F within 90 days before / 30 days after SOC", "pass",
                    f"F2F {fmt(f2f)} is {abs(delta)} day(s) {'before' if delta < 0 else 'after'} SOC {fmt(soc_date)}.",
                    ex.get("f2f_quote", "")))
            else:
                where = f"{-delta} days before" if delta < 0 else f"{delta} days after"
                checks.append(Check("C6", "F2F within 90 days before / 30 days after SOC", "stop",
                    f"F2F dated {fmt(f2f)} is {where} the SOC date of {fmt(soc_date)} (allowed: 90 days before to "
                    f"30 days after). Please provide an F2F encounter within the window.",
                    ex.get("f2f_quote", ""), hold_reason="F2F_OUT_OF_WINDOW"))
    else:
        checks.append(Check("C6", "F2F within 90 days before / 30 days after SOC", "pass",
            f"Not required for {visit_type} visits."))

    secs = ex.get("secondary_diagnoses") or []
    if secs:
        checks.append(Check("C7", "Secondary diagnoses present", "pass",
            f"{len(secs)} secondary diagnos{'is' if len(secs) == 1 else 'es'} listed."))
    else:
        checks.append(Check("C7", "Secondary diagnoses present", "warn",
            "No secondary diagnoses are listed by the physician. Check the nurse notes for comorbidities that may "
            "need physician confirmation."))
    return checks


def _shift(d: date, days: int) -> date:
    from datetime import timedelta

    return d + timedelta(days=days)
