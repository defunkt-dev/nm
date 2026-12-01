"""Read-side helpers: chart context, queues, dashboard metrics."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config, tat
from app.models import (HOLD_REASON_LABEL, Agency, CheckResult, CodeFlag, CodeSet, Document, EMRWrite, Event, Hold,
                        QAReview, Role, Status, Visit, utcnow)
from app.rules import qa as qa_rules
from app.rules.codes import evaluate

INTERNAL_EVENT_TYPES = {"qa_scored", "codes_saved", "ai_failed", "step3", "to_coder"}


def local(dt: datetime | None) -> str:
    if not dt:
        return ""
    return dt.replace(tzinfo=timezone.utc).astimezone(config.TZ).strftime("%b %d, %I:%M %p CT").replace(" 0", " ")


def events_for(s: Session, visit_ids: list[int]) -> dict[int, list[Event]]:
    out: dict[int, list[Event]] = defaultdict(list)
    if not visit_ids:
        return out
    for e in s.scalars(select(Event).where(Event.visit_id.in_(visit_ids)).order_by(Event.at, Event.id)).all():
        out[e.visit_id].append(e)
    return out


def clocks_for(s: Session, visits: list[Visit], now=None) -> dict[int, tat.Clock]:
    now = now or utcnow()
    evs = events_for(s, [v.id for v in visits])
    return {v.id: tat.compute(evs.get(v.id, []), now) for v in visits}


def open_hold(s: Session, visit: Visit) -> Hold | None:
    return s.scalars(select(Hold).where(Hold.visit_id == visit.id, Hold.status == "open")).first()


def latest_set(s: Session, visit: Visit, source: str, before_round: int | None = None) -> CodeSet | None:
    q = select(CodeSet).where(CodeSet.visit_id == visit.id, CodeSet.source == source)
    if before_round is not None:
        q = q.where(CodeSet.round < before_round)
    return s.scalars(q.order_by(CodeSet.round.desc(), CodeSet.id.desc())).first()


def nurse_text(s: Session, visit: Visit) -> str:
    d = s.scalars(select(Document).where(Document.visit_id == visit.id, Document.kind == "nurse_note")).first()
    return d.text if d else ""


def all_notes_text(s: Session, visit: Visit) -> str:
    docs = s.scalars(select(Document).where(Document.visit_id == visit.id)).all()
    return "\n".join(d.text or "" for d in docs)


def code_list(cs: CodeSet | None) -> list[dict]:
    if not cs:
        return []
    return [{"code": l.icd10, "description": l.description, "evidence": l.evidence or [], "note": l.note,
             "qa_comment": l.qa_comment, "symptom_rating": l.symptom_rating, "rating_quote": l.rating_quote}
            for l in cs.lines]


def chart_context(s: Session, visit: Visit, role: str, now=None) -> dict:
    now = now or utcnow()
    evs = s.scalars(select(Event).where(Event.visit_id == visit.id).order_by(Event.at, Event.id)).all()
    clock = tat.compute(evs, now)
    docs = s.scalars(select(Document).where(Document.visit_id == visit.id).order_by(Document.created_at, Document.id)).all()
    physician_docs = [d for d in docs if d.kind in ("physician", "hold_response")]
    nurse_doc = next((d for d in docs if d.kind == "nurse_note"), None)
    checks = s.scalars(select(CheckResult).where(CheckResult.visit_id == visit.id, CheckResult.round == visit.round)
                       .order_by(CheckResult.check_code)).all()
    flags = s.scalars(select(CodeFlag).where(CodeFlag.visit_id == visit.id, CodeFlag.round == visit.round)).all()
    ai_set = latest_set(s, visit, "AI")
    coder_set = latest_set(s, visit, "CODER")
    prev_coder = latest_set(s, visit, "CODER", before_round=coder_set.round) if (coder_set and visit.recode) else None
    qa_set = latest_set(s, visit, "QA")
    qa_review = s.scalars(select(QAReview).where(QAReview.visit_id == visit.id).order_by(QAReview.id.desc())).first()
    hold = open_hold(s, visit)
    holds = s.scalars(select(Hold).where(Hold.visit_id == visit.id).order_by(Hold.sent_at)).all()
    emr = s.scalars(select(EMRWrite).where(EMRWrite.visit_id == visit.id).order_by(EMRWrite.id)).all()
    notes = "\n".join(d.text or "" for d in docs)

    working = code_list(qa_set if (visit.status == Status.QA_REVIEW and qa_set) else coder_set)
    findings = [f.as_dict() for f in evaluate([c["code"] for c in working], notes)] if working or visit.status in (
        Status.CODER_REVIEW, Status.QA_REVIEW) else []

    comparison = None
    if ai_set or coder_set:
        ai_codes = [c["code"] for c in code_list(ai_set)]
        coder_codes = [c["code"] for c in code_list(coder_set)]
        qa_codes = [c["code"] for c in code_list(qa_set)] if qa_set else None
        rows = []
        n = max(len(ai_codes), len(coder_codes), len(qa_codes or []))
        verdicts = qa_rules.verdicts(coder_codes, qa_codes) if qa_codes is not None else {}
        for i in range(n):
            c = coder_codes[i] if i < len(coder_codes) else ""
            rows.append({"pos": i + 1, "ai": ai_codes[i] if i < len(ai_codes) else "",
                         "coder": c, "qa": (qa_codes[i] if qa_codes and i < len(qa_codes) else ""),
                         "verdict": verdicts.get(c, "") if c else ""})
        comparison = {"rows": rows, "has_qa": qa_codes is not None}

    timeline = [e for e in evs if role != Role.AGENCY or e.type not in INTERNAL_EVENT_TYPES]
    hold_age_h = tat.business_hours_since(hold.sent_at, now) if hold else 0
    return {
        "visit": visit, "patient": visit.patient, "clock": clock, "docs": physician_docs, "nurse_doc": nurse_doc,
        "checks": checks, "flags": flags,
        "nurse_only": [f for f in flags if f.kind == "nurse_only"],
        "invalid_ai": [f for f in flags if f.kind == "invalid_ai_code"],
        "no_nurse_ev": [f for f in flags if f.kind == "no_nurse_evidence"],
        "ai_set": ai_set, "coder_set": coder_set, "prev_coder": prev_coder, "qa_set": qa_set,
        "working": working, "coder_codes": code_list(coder_set), "ai_codes": code_list(ai_set),
        "prev_codes": code_list(prev_coder), "qa_codes": code_list(qa_set),
        "findings": findings, "comparison": comparison, "qa_review": qa_review,
        "hold": hold, "holds": holds, "hold_age_h": hold_age_h,
        "hold_age_alert": bool(hold) and hold_age_h > config.HOLD_AGE_ALERT_HOURS,
        "emr": emr, "timeline": timeline, "hold_reason_label": HOLD_REASON_LABEL,
    }


# ------------------------------------------------------------------ dashboard (R-DASH-*)
def metrics(s: Session, agency_ids: list[int], now=None, per_coder: bool = False) -> dict:
    now = now or utcnow()
    visits = s.scalars(select(Visit).where(Visit.agency_id.in_(agency_ids))).all()
    evs = events_for(s, [v.id for v in visits])
    clocks = {v.id: tat.compute(evs.get(v.id, []), now) for v in visits}
    status_counts = Counter(v.status for v in visits)
    started = [v for v in visits if clocks[v.id].state != "not_started"]
    done = [v for v in visits if clocks[v.id].state == "stopped"]
    holds = s.scalars(select(Hold).where(Hold.agency_id.in_(agency_ids))).all()
    visits_with_hold = {h.visit_id for h in holds}
    resolved = [h for h in holds if h.resolved_at]
    open_by_reason = Counter()
    for h in holds:
        if h.status == "open":
            for it in h.items:
                open_by_reason[HOLD_REASON_LABEL.get(it.reason, it.reason)] += 1
    reviews = s.scalars(select(QAReview).where(QAReview.agency_id.in_(agency_ids))).all()

    def avg(xs):
        xs = list(xs)
        return sum(xs) / len(xs) if xs else None

    out = {
        "total": len(visits),
        "status_counts": {Status.LABEL[st]: status_counts.get(st, 0) for st in Status.ALL},
        "avg_tat_done": avg(clocks[v.id].elapsed_hours for v in done),
        "pct_within_48": (100 * sum(1 for v in done if clocks[v.id].elapsed_hours <= config.TAT_TARGET_HOURS) / len(done)) if done else None,
        "overdue": sum(1 for v in started if clocks[v.id].overdue and clocks[v.id].state != "stopped"),
        "due_soon": sum(1 for v in started if clocks[v.id].due_soon),
        "hold_rate": (100 * len(visits_with_hold & {v.id for v in started}) / len(started)) if started else None,
        "avg_hold_hours": avg(tat.business_hours_since(h.sent_at, h.resolved_at) for h in resolved),
        "open_holds_by_reason": dict(open_by_reason),
        "qa_avg": avg(r.score for r in reviews),
        "qa_pct_98": (100 * sum(1 for r in reviews if r.score >= 98) / len(reviews)) if reviews else None,
        "qa_primary_errors": sum(r.primary_errors for r in reviews),
        "qa_secondary_errors": sum(r.secondary_errors for r in reviews),
        "qa_count": len(reviews),
        "ready_to_bill": status_counts.get(Status.READY_TO_BILL, 0),
    }
    if per_coder:
        by = defaultdict(list)
        for r in reviews:
            by[r.coder_name].append(r.score)
        out["per_coder"] = {k: (sum(v) / len(v), len(v)) for k, v in by.items()}
    return out


def agencies(s: Session) -> list[Agency]:
    return s.scalars(select(Agency).order_by(Agency.id)).all()
