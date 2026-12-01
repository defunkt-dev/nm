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
        "steps": stepper(visit, evs, holds),
        "tat_bd": tat.breakdown(evs, now),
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
    """Agencies shown in the Manager view: excludes the automated-test account's agency."""
    from app.models import User
    test_ids = select(User.agency_id).where(User.key.in_(config.TEST_USER_KEYS))
    return s.scalars(select(Agency).where(Agency.id.not_in(test_ids)).order_by(Agency.id)).all()


# ------------------------------------------------------------------ lists (R-LIST-02/03)
PAGE_SIZE = 25
SORTS = {
    "patient": lambda v, c: v.patient.name.lower(),
    "soc": lambda v, c: v.soc_date,
    "branch": lambda v, c: (v.branch.name if v.branch else ""),
    "received": lambda v, c: v.received_at or datetime.min,
    "status": lambda v, c: Status.ALL.index(v.status),
    "tat": lambda v, c: (c.state == "stopped", c.state == "not_started", c.remaining_hours),
    "coded_by": lambda v, c: v.coded_by or "~",
    "qa_by": lambda v, c: v.qa_by or "~",
}


def list_params(request) -> dict:
    q = request.query_params
    page = q.get("page", "1")
    return {
        "q": (q.get("q") or "").strip(), "status": q.get("status") or "", "type": q.get("type") or "",
        "branch": q.get("branch") or "", "due": q.get("due") or "", "agency": q.get("agency") or "",
        "sort": q.get("sort") if q.get("sort") in SORTS else "", "dir": "desc" if q.get("dir") == "desc" else "asc",
        "page": max(1, int(page)) if page.isdigit() else 1, "tab": q.get("tab") or "",
    }


def filter_sort_page(visits: list[Visit], clocks: dict, p: dict, default_sort: str = "tat",
                     default_dir: str = "asc") -> dict:
    rows = visits
    if p["q"]:
        needle = p["q"].lower()
        rows = [v for v in rows if needle in v.patient.name.lower() or needle in (v.patient.mrn or "").lower()]
    if p["status"]:
        rows = [v for v in rows if v.status == p["status"]]
    if p["type"]:
        rows = [v for v in rows if v.visit_type == p["type"]]
    if p["branch"]:
        rows = [v for v in rows if v.branch and v.branch.name == p["branch"]]
    if p["agency"]:
        rows = [v for v in rows if str(v.agency_id) == p["agency"]]
    if p["due"] == "overdue":
        rows = [v for v in rows if clocks[v.id].overdue and clocks[v.id].state != "stopped"]
    elif p["due"] == "due_soon":
        rows = [v for v in rows if clocks[v.id].due_soon]
    sort = p["sort"] or default_sort
    direction = p["dir"] if p["sort"] else default_dir
    rows = sorted(rows, key=lambda v: SORTS[sort](v, clocks[v.id]), reverse=direction == "desc")
    total = len(rows)
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(p["page"], pages)
    return {"rows": rows[(page - 1) * PAGE_SIZE: page * PAGE_SIZE], "total": total, "page": page, "pages": pages,
            "sort": sort, "dir": direction, "start": (page - 1) * PAGE_SIZE + 1 if total else 0,
            "end": min(page * PAGE_SIZE, total)}


def weekly_qa(s: Session, agency_ids: list[int], weeks: int = 6, per_coder: bool = True, now=None) -> dict:
    """R-DASH-05: average QA score per week (Mon-start, CT), overall and per coder."""
    now = now or utcnow()
    reviews = s.scalars(select(QAReview).where(QAReview.agency_id.in_(agency_ids))).all()
    today = now.replace(tzinfo=timezone.utc).astimezone(config.TZ).date()
    from datetime import timedelta
    this_monday = today - timedelta(days=today.weekday())
    week_starts = [this_monday - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    def wk(r):
        d = r.created_at.replace(tzinfo=timezone.utc).astimezone(config.TZ).date()
        return d - timedelta(days=d.weekday())
    overall, by_coder = defaultdict(list), defaultdict(lambda: defaultdict(list))
    for r in reviews:
        w = wk(r)
        if w in week_starts:
            overall[w].append(r.score)
            by_coder[r.coder_name][w].append(r.score)
    avg = lambda xs: (sum(xs) / len(xs), len(xs)) if xs else None  # noqa: E731
    return {
        "weeks": week_starts,
        "overall": [avg(overall[w]) for w in week_starts],
        "coders": {c: [avg(d[w]) for w in week_starts] for c, d in sorted(by_coder.items())} if per_coder else {},
    }


# ------------------------------------------------------------------ stepper (deck slide 8)
STEPS = [
    (1, "Visit created", "Visit"), (2, "AI validates F2F", "F2F check"), (3, "AI codes chart", "AI coding"),
    (4, "Coder reviews", "Coder review"), (5, "Hold for missing docs", "Hold"), (6, "AI re-checks", "Re-check"),
    (7, "Coder updates", "Re-code"), (8, "QA audits", "QA"), (9, "Codes to EMR", "EMR"), (10, "Green light", "Ready to bill"),
]


def stepper(visit: Visit, events: list[Event], holds: list) -> list[dict]:
    """State per step: done / current / hold / failed / upcoming / skipped, with when/who from the event log."""
    first = {}
    last = {}
    for e in events:
        first.setdefault(e.type, e)
        last[e.type] = e
    had_hold = bool(holds)
    st = visit.status
    S = Status
    # index of the current step
    if st == S.AWAITING_NURSE_NOTES:
        cur = 1
    elif st == S.PROCESSING:
        cur = 6 if had_hold else 2
    elif st == S.ON_HOLD:
        cur = 5
    elif st == S.CODER_REVIEW:
        cur = 7 if visit.recode or had_hold else 4
    elif st == S.QA_REVIEW:
        cur = 8
    elif st in (S.WRITING_TO_EMR, S.EMR_WRITE_FAILED):
        cur = 9
    else:
        cur = 11
    ev_for = {1: first.get("nurse_submitted") or first.get("visit_created"), 2: first.get("step2"),
              3: first.get("step3"), 4: first.get("approved") if not had_hold else first.get("to_coder"),
              5: first.get("hold_sent"), 6: last.get("hold_resolved"), 7: last.get("approved") if had_hold else None,
              8: last.get("qa_done"), 9: last.get("emr_written") or last.get("emr_failed"), 10: last.get("ready_to_bill")}
    out = []
    for n, deck, short in STEPS:
        if n in (5, 6, 7) and not had_hold:
            state = "skipped" if cur >= 8 else "optional"
        elif n < cur:
            state = "done"
        elif n == cur:
            state = {S.ON_HOLD: "hold", S.EMR_WRITE_FAILED: "failed"}.get(st, "current")
        else:
            state = "upcoming"
        # a chart that went to hold straight from Step 2 never reached 3/4; coding happens in 6/7 instead
        if n in (3, 4) and had_hold and holds[0].source == "AI" and state == "done":
            state = "bypassed"
        e = ev_for.get(n)
        tip = f"{deck}" + (f" — {local(e.at)} · {e.actor}" if e and state in ("done", "current", "hold", "failed") else "")
        out.append({"n": n, "label": short, "deck": deck, "state": state, "tip": tip,
                    "count": len(holds) if n == 5 and len(holds) > 1 else 0})
    return out
