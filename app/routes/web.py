"""All web routes. Every write goes through auth.load_visit(write=True) + workflow transitions."""
from __future__ import annotations

import csv
import io
import json
from datetime import date

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select

from app import config, db
from app.ai import jobs
from app.auth import Ctx, authenticate, current, load_visit, require_role
from app.codes_ref import clinical_group_names, lookup, search
from app.models import (HOLD_REASON_LABEL, HOLD_REASONS, VISIT_TYPES, Agency, CodeLine, CodeSet, Document, Hold,
                        HoldItem, Patient, QAReview, Role, Status, Visit, utcnow)
from app.pdfutil import is_pdf
from app.pipeline import final_code_set
from app.rules import qa as qa_rules
from app.rules.codes import blocking, evaluate
from app.seed import content
from app.seed.seed import reset_agency, sample_signed_f2f
from app.templating import render
from app.views import (agencies, all_notes_text, chart_context, clocks_for, filter_sort_page, latest_set, list_params,
                       metrics, open_hold, weekly_qa)
from app.workflow import StaleError, WorkflowError, bump, check_version, enqueue, log, transition

router = APIRouter()


# ------------------------------------------------------------------ helpers
def flash(request: Request, msg: str, kind: str = "ok") -> None:
    # Reassign (don't append in place): the session only saves when a key is set, so an in-place append to an
    # already-pending list was silently lost.
    request.session["flash"] = [*request.session.get("flash", []), [kind, msg]]


def back(request: Request, default: str = "/") -> RedirectResponse:
    return RedirectResponse(request.headers.get("referer") or default, status_code=303)


def to_chart(visit_id: int) -> RedirectResponse:
    return RedirectResponse(f"/visits/{visit_id}", status_code=303)


async def form(request: Request) -> dict:
    return await request.form()


def parse_codes(raw: str | None) -> list[dict]:
    # The editor always sends a JSON array ("[]" when the coder removed everything). A missing value means the
    # editor did not load: refuse rather than wipe the saved codes.
    if raw is None or not str(raw).strip():
        raise WorkflowError("The code editor did not load, so nothing was saved. Refresh the page and try again.")
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError:
        raise WorkflowError("Could not read the code list. Please try again.")
    out = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and str(item.get("code", "")).strip():
            rating = item.get("symptom_rating")
            try:
                rating = int(rating) if rating not in (None, "") else None
            except (TypeError, ValueError):
                rating = None
            if rating is not None and not 0 <= rating <= 4:
                rating = None
            out.append({"code": str(item["code"]).strip().upper(), "note": str(item.get("note", ""))[:1000],
                        "qa_comment": str(item.get("qa_comment", ""))[:1000], "symptom_rating": rating})
    return out


def write_lines(cs: CodeSet, items: list[dict], evidence_from: list[CodeSet]) -> None:
    ev_by_code, rating_q = {}, {}
    for src in evidence_from:
        for l in (src.lines if src else []):
            ev_by_code.setdefault(l.icd10, l.evidence)
            rating_q.setdefault(l.icd10, l.rating_quote)
    cs.lines.clear()
    for i, it in enumerate(items):
        info = lookup(it["code"])
        dotted = info.dotted if info else it["code"]
        cs.lines.append(CodeLine(position=i, icd10=dotted, description=info.description if info else "(invalid code)",
                                 evidence=ev_by_code.get(dotted) or ([{"source": "coder", "quote": it["note"]}] if it["note"] else []),
                                 note=it["note"], qa_comment=it.get("qa_comment", ""),
                                 symptom_rating=it.get("symptom_rating"), rating_quote=rating_q.get(dotted, "")))


def guard(fn):
    """Turn workflow errors into a flash message + redirect back to the chart."""
    import functools

    @functools.wraps(fn)
    async def wrapper(request: Request, *a, **kw):
        with db.session_scope() as s:      # authentication first, before any input is read or validated
            current(request, s)
        try:
            return await fn(request, *a, **kw)
        except StaleError as e:
            flash(request, str(e), "warn")
        except WorkflowError as e:
            flash(request, str(e), "error")
        vid = kw.get("visit_id")
        return to_chart(vid) if vid else back(request)
    return wrapper


# ------------------------------------------------------------------ auth
@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return render(request, "login.html", {"users": config.USERS})


@router.post("/login")
async def login(request: Request):
    f = await form(request)
    with db.session_scope() as s:
        user = authenticate(s, f.get("email", ""), f.get("password", ""))
        if not user:
            return render(request, "login.html", {"error": "Email or password is incorrect.", "email": f.get("email", "")},
                          status_code=401)
        request.session.clear()
        request.session["user_id"] = user.id
        request.session["role"] = Role.AGENCY
    return RedirectResponse("/", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.post("/role")
async def switch_role(request: Request):
    f = await form(request)
    role = f.get("role")
    with db.session_scope() as s:
        current(request, s)
    if role in Role.SWITCHABLE:
        request.session["role"] = role
    return RedirectResponse(HOME[role] if role in HOME else "/", status_code=303)


HOME = {Role.AGENCY: "/agency", Role.CODER: "/coder", Role.QA: "/qa", Role.MANAGER: "/manager"}


@router.get("/")
def home(request: Request):
    with db.session_scope() as s:
        ctx = current(request, s)
    return RedirectResponse(HOME[ctx.role], status_code=303)


@router.get("/healthz")
def healthz():
    return {"ok": True}


# ------------------------------------------------------------------ agency
def _branch_names(s, agency_ids):
    from app.models import Branch
    return sorted({b.name for b in s.scalars(select(Branch).where(Branch.agency_id.in_(agency_ids))).all()})


@router.get("/agency", response_class=HTMLResponse)
def agency_home(request: Request):
    with db.session_scope() as s:
        ctx = current(request, s)
        visits = s.scalars(select(Visit).where(Visit.agency_id == ctx.agency_id)).all()
        clocks = clocks_for(s, visits)
        holds = {h.visit_id: h for h in s.scalars(select(Hold).where(Hold.agency_id == ctx.agency_id, Hold.status == "open")).all()}
        action = [v for v in visits if v.status in (Status.ON_HOLD, Status.AWAITING_NURSE_NOTES)]
        # most urgent first: holds by age (oldest first), then awaiting nurse notes by creation
        action.sort(key=lambda v: (v.status != Status.ON_HOLD, holds[v.id].sent_at if v.id in holds else v.created_at))
        p = list_params(request)
        tab = p["tab"] or ("action" if action else "all")
        res = filter_sort_page(visits, clocks, p, default_sort="received", default_dir="desc")
        from app import tat as _tat
        hold_age = {vid: _tat.business_hours_since(h.sent_at, utcnow()) for vid, h in holds.items()}
        return render(request, "agency.html", {"ctx": ctx, "action": action, "clocks": clocks, "holds": holds, "tab": tab,
                                               "hold_age": hold_age,
                                               "res": res, "p": p, "branches": _branch_names(s, [ctx.agency_id]),
                                               "total": len(visits)})


@router.get("/agency/visits/new", response_class=HTMLResponse)
def new_visit_page(request: Request):
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.AGENCY)
        from app.models import Branch
        patients = s.scalars(select(Patient).where(Patient.agency_id == ctx.agency_id).order_by(Patient.name)).all()
        branches = s.scalars(select(Branch).where(Branch.agency_id == ctx.agency_id).order_by(Branch.id)).all()
        return render(request, "visit_new.html", {"ctx": ctx, "patients": patients, "visit_types": VISIT_TYPES,
                                                  "branches": branches,
                                                  "today": date.today().isoformat()})


def _read_upload(upload) -> tuple[bytes, str] | None:
    if upload is None or not getattr(upload, "filename", ""):
        return None
    data = upload.file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise WorkflowError("File is larger than 10 MB.")
    if not data:
        return None
    if not is_pdf(data):
        raise WorkflowError(f"{upload.filename} is not a PDF. Upload a PDF, or paste the text instead.")
    return data, upload.filename


@router.post("/agency/visits")
@guard
async def create_visit(request: Request):
    f = await form(request)
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.AGENCY)
        pid = f.get("patient_id") or ""
        if pid and pid != "new":
            patient = s.get(Patient, int(pid))
            if not patient or patient.agency_id != ctx.agency_id:
                raise WorkflowError("Pick a patient.")
        else:
            name = (f.get("patient_name") or "").strip()
            if not name:
                raise WorkflowError("Patient name is required.")
            dob = date.fromisoformat(f["dob"]) if f.get("dob") else None
            patient = Patient(agency_id=ctx.agency_id, name=name, dob=dob, mrn=(f.get("mrn") or "").strip())
            s.add(patient)
            s.flush()
        vtype = f.get("visit_type") if f.get("visit_type") in VISIT_TYPES else "SOC"
        try:
            soc = date.fromisoformat(f.get("soc_date") or "")
        except ValueError:
            raise WorkflowError("SOC date is required.")
        dup = s.scalar(select(Visit).where(Visit.agency_id == ctx.agency_id, Visit.patient_id == patient.id,
                                           Visit.visit_type == vtype, Visit.soc_date == soc))
        if dup:
            dup_id = dup.id
            s.rollback()
            flash(request, "This visit already exists (same patient, visit type and SOC date), so it was opened instead.", "warn")
            return to_chart(dup_id)
        visit = Visit(agency_id=ctx.agency_id, patient_id=patient.id, visit_type=vtype, soc_date=soc,
                      physician_name=(f.get("physician_name") or "").strip(),
                      nurse_name=(f.get("nurse_name") or "").strip(), nurse_visit_date=soc,
                      branch_id=_branch_id(s, ctx, f.get("branch_id")))
        s.add(visit)
        s.flush()
        log(s, visit, ctx.actor, "visit_created", f"Visit created ({vtype}, SOC {soc.strftime('%m/%d/%Y')}).")
        _add_physician_doc(s, ctx, visit, f)
        vid = visit.id
    flash(request, "Visit created.")
    return to_chart(vid)


def _branch_id(s, ctx: Ctx, raw) -> int:
    from app.models import Branch
    try:
        b = s.get(Branch, int(raw))
    except (TypeError, ValueError):
        b = None
    if not b or b.agency_id != ctx.agency_id:
        raise WorkflowError("Choose a branch.")
    return b.id


def _add_physician_doc(s, ctx: Ctx, visit: Visit, f) -> bool:
    up = _read_upload(f.get("physician_file"))
    text = (f.get("physician_text") or "").strip()
    added = False
    if up:
        data, fname = up
        s.add(Document(agency_id=visit.agency_id, visit_id=visit.id, kind="physician", source="upload",
                       title=f.get("physician_title") or "Physician document", filename=fname,
                       mime="application/pdf", data=data, uploaded_by=ctx.user.name))
        log(s, visit, ctx.actor, "document_uploaded", f"Physician document uploaded ({fname}).")
        added = True
    if text:
        s.add(Document(agency_id=visit.agency_id, visit_id=visit.id, kind="physician", source="paste",
                       title=f.get("physician_title") or "Physician note (pasted)", text=text, uploaded_by=ctx.user.name))
        log(s, visit, ctx.actor, "document_uploaded", "Physician note pasted.")
        added = True
    return added


@router.post("/visits/{visit_id}/documents")
@guard
async def add_document(request: Request, visit_id: int):
    f = await form(request)
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.AGENCY)
        visit = load_visit(s, ctx, visit_id, write=True)
        if visit.status != Status.AWAITING_NURSE_NOTES:
            raise WorkflowError("Documents can only be added before nurse notes are submitted, or in a hold response.")
        if not _add_physician_doc(s, ctx, visit, f):
            raise WorkflowError("Choose a PDF or paste the note text.")
        bump(visit)
    flash(request, "Document added.")
    return to_chart(visit_id)


@router.post("/visits/{visit_id}/nurse")
@guard
async def nurse_notes(request: Request, visit_id: int):
    f = await form(request)
    action = f.get("action")
    text = (f.get("notes") or "").strip()
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.AGENCY)
        visit = load_visit(s, ctx, visit_id, write=True)
        if visit.status != Status.AWAITING_NURSE_NOTES:
            raise WorkflowError("Nurse notes were already submitted and are locked.")
        if f.get("nurse_name"):
            visit.nurse_name = f["nurse_name"].strip()
        if f.get("nurse_visit_date"):
            visit.nurse_visit_date = date.fromisoformat(f["nurse_visit_date"])
        visit.nurse_notes_draft = text
        if action == "draft":
            bump(visit, f.get("version"))
            flash(request, "Draft saved. The clock starts when you submit.")
            return to_chart(visit_id)
        if len(text) < config.MIN_NURSE_NOTE_CHARS:
            raise WorkflowError(f"Nurse notes must be at least {config.MIN_NURSE_NOTE_CHARS} characters.")
        if not visit.nurse_name:
            raise WorkflowError("Enter the nurse's name.")
        s.add(Document(agency_id=visit.agency_id, visit_id=visit.id, kind="nurse_note", source="typed",
                       title="Nurse visit notes", text=text, uploaded_by=visit.nurse_name))
        transition(s, visit, Status.PROCESSING, f.get("version"))
        visit.received_at = utcnow()
        log(s, visit, ctx.actor, "nurse_submitted", f"Nurse notes submitted by {visit.nurse_name} — visit complete.",
            clock="start")
        enqueue(s, visit, "ai_process")
    jobs.wake()
    flash(request, "Submitted. The AI is checking the F2F and coding the chart…")
    return to_chart(visit_id)


@router.post("/visits/{visit_id}/hold/resolve")
@guard
async def resolve_hold(request: Request, visit_id: int):
    f = await form(request)
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.AGENCY)
        visit = load_visit(s, ctx, visit_id, write=True)
        hold = open_hold(s, visit)
        if visit.status != Status.ON_HOLD or not hold:
            raise WorkflowError("This chart has no open hold.")
        uploads = [u for u in f.getlist("files") if getattr(u, "filename", "")]
        text = (f.get("response_text") or "").strip()
        note = (f.get("note") or "").strip()
        if not uploads and not text and not note:
            raise WorkflowError("Attach a document, paste text, or add a note before submitting.")
        transition(s, visit, Status.PROCESSING, f.get("version"))
        names = []
        for u in uploads:
            data, fname = _read_upload(u)
            s.add(Document(agency_id=visit.agency_id, visit_id=visit.id, kind="hold_response", source="upload",
                           title=f"Hold response: {fname}", filename=fname, mime="application/pdf", data=data,
                           hold_id=hold.id, uploaded_by=ctx.user.name))
            names.append(fname)
        if text or note:
            body = "\n\n".join(x for x in (text, f"Agency note: {note}" if note else "") if x)
            s.add(Document(agency_id=visit.agency_id, visit_id=visit.id, kind="hold_response", source="paste",
                           title="Hold response (text)", text=body, hold_id=hold.id, uploaded_by=ctx.user.name))
        hold.status = "resolved"
        hold.resolved_at = utcnow()
        hold.resolved_by = ctx.user.name
        hold.resolution_note = note
        log(s, visit, ctx.actor, "hold_resolved",
            "Agency responded to hold" + (f" with {', '.join(names)}" if names else "") + ". AI re-checking.",
            {"hold_id": hold.id}, clock="resume")
        enqueue(s, visit, "ai_process")
    jobs.wake()
    flash(request, "Response sent. The AI is re-checking the chart with the new documentation…")
    return to_chart(visit_id)


# ------------------------------------------------------------------ chart
@router.get("/visits/{visit_id}", response_class=HTMLResponse)
def chart(request: Request, visit_id: int):
    with db.session_scope() as s:
        ctx = current(request, s)
        visit = load_visit(s, ctx, visit_id)
        data = chart_context(s, visit, ctx.role)
        agency = s.get(Agency, visit.agency_id)
        return render(request, "chart.html", {"ctx": ctx, **data, "agency": agency, "hold_reasons": HOLD_REASONS,
                                              "read_only": visit.agency_id != ctx.agency_id or ctx.is_manager,
                                              "groups": clinical_group_names()})


@router.get("/visits/{visit_id}/status.json")
def chart_status(request: Request, visit_id: int):
    with db.session_scope() as s:
        ctx = current(request, s)
        v = load_visit(s, ctx, visit_id)
        return {"status": v.status, "version": v.version}


@router.post("/visits/{visit_id}/codes/check")
async def codes_check(request: Request, visit_id: int):
    with db.session_scope() as s:                 # check login and access before reading the body
        ctx = current(request, s)
        visit = load_visit(s, ctx, visit_id)
        notes = all_notes_text(s, visit)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "expected an object"}, status_code=400)
    codes = [str(c) for c in (body.get("codes") or [])][:50]
    infos = []
    for c in codes:
        i = lookup(c)
        infos.append({"code": i.dotted if i else c.upper(), "description": i.description if i else None,
                      "primary_ok": bool(i and i.primary_ok)})
    return {"findings": [f.as_dict() for f in evaluate(codes, notes)], "codes": infos}


@router.get("/api/codes")
def code_search(request: Request, q: str = "", primary: int = 0):
    with db.session_scope() as s:
        current(request, s)
    names = clinical_group_names()
    return [{"code": i.dotted, "description": i.description, "primary_ok": i.primary_ok,
             "group": names.get(i.clinical_group, "")} for i in search(q, 25, bool(primary))]


@router.post("/visits/{visit_id}/codes")
@guard
async def save_codes(request: Request, visit_id: int):
    f = await form(request)
    items = parse_codes(f.get("codes_json"))
    action = f.get("action", "save")
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.CODER)
        visit = load_visit(s, ctx, visit_id, write=True)
        check_version(visit, f.get("version"))        # stale page → "refresh" message, before any status check
        if visit.status != Status.CODER_REVIEW:
            raise WorkflowError("This chart is not in coder review.")
        coder_set = latest_set(s, visit, "CODER")
        ai_set = latest_set(s, visit, "AI")
        prev = latest_set(s, visit, "CODER", before_round=coder_set.round)
        write_lines(coder_set, items, [coder_set, ai_set, prev])
        coder_set.created_by = ctx.user.name
        if action == "approve":
            blocks = blocking(evaluate([i["code"] for i in items], all_notes_text(s, visit)))
            if blocks:
                s.flush()
                bump(visit, f.get("version"))
                flash(request, "Saved, but can't approve yet: " + " ".join(b.message for b in blocks), "error")
                return to_chart(visit_id)
            transition(s, visit, Status.QA_REVIEW, f.get("version"))
            visit.coded_by = ctx.user.name
            qa_set = CodeSet(visit_id=visit.id, round=coder_set.round, source="QA", created_by="(copy of coder)")
            write_lines(qa_set, items, [coder_set])
            s.add(qa_set)
            log(s, visit, ctx.actor, "approved", f"Coder approved {len(items)} code(s) → QA.",
                {"codes": [l.icd10 for l in coder_set.lines]})
            msg = "Approved and sent to QA."
        else:
            bump(visit, f.get("version"))
            log(s, visit, ctx.actor, "codes_saved", f"Coder saved {len(items)} code(s).")
            msg = "Saved."
    flash(request, msg)
    return to_chart(visit_id)


@router.post("/visits/{visit_id}/hold")
@guard
async def place_hold(request: Request, visit_id: int):
    f = await form(request)
    try:
        items = json.loads(f.get("items_json") or "[]")
    except json.JSONDecodeError:
        items = []
    valid = dict(HOLD_REASONS)
    clean = []
    for it in items if isinstance(items, list) else []:
        reason, note = str(it.get("reason", "")), str(it.get("note", "")).strip()
        if reason not in valid:
            raise WorkflowError("Every hold item needs a reason.")
        if not note:
            raise WorkflowError("Every hold item needs a note saying exactly what's needed.")
        clean.append(HoldItem(reason=reason, note=note[:2000], code_ref=str(it.get("code_ref", ""))[:120]))
    if not clean:
        raise WorkflowError("Add at least one hold item.")
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.CODER)
        visit = load_visit(s, ctx, visit_id, write=True)
        check_version(visit, f.get("version"))
        if open_hold(s, visit):
            raise WorkflowError("This chart already has an open hold.")
        if f.get("codes_json"):
            coder_set = latest_set(s, visit, "CODER")
            if coder_set and visit.status == Status.CODER_REVIEW:
                write_lines(coder_set, parse_codes(f.get("codes_json")), [coder_set, latest_set(s, visit, "AI")])
        transition(s, visit, Status.ON_HOLD, f.get("version"))
        hold = Hold(agency_id=visit.agency_id, visit_id=visit.id, source="CODER", created_by=ctx.user.name)
        hold.items = clean
        s.add(hold)
        s.flush()
        log(s, visit, ctx.actor, "hold_sent", f"Hold sent to agency ({len(clean)} item{'s' if len(clean) > 1 else ''}).",
            {"hold_id": hold.id, "items": [c.reason for c in clean]}, clock="pause")
    flash(request, "Hold sent to the agency. The clock is paused.")
    return to_chart(visit_id)


@router.post("/visits/{visit_id}/qa")
@guard
async def qa_submit(request: Request, visit_id: int):
    f = await form(request)
    items = parse_codes(f.get("codes_json"))
    action = f.get("action", "save")
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.QA)
        visit = load_visit(s, ctx, visit_id, write=True)
        check_version(visit, f.get("version"))
        if visit.status != Status.QA_REVIEW:
            raise WorkflowError("This chart is not in QA review.")
        coder_set = latest_set(s, visit, "CODER")
        qa_set = latest_set(s, visit, "QA")
        write_lines(qa_set, items, [qa_set, coder_set, latest_set(s, visit, "AI")])
        qa_set.created_by = ctx.user.name
        if action != "submit":
            bump(visit, f.get("version"))
            flash(request, "QA draft saved.")
            return to_chart(visit_id)
        blocks = blocking(evaluate([i["code"] for i in items], all_notes_text(s, visit)))
        if blocks:
            s.flush()
            bump(visit, f.get("version"))
            flash(request, "Saved, but can't submit yet: " + " ".join(b.message for b in blocks), "error")
            return to_chart(visit_id)
        coder_codes = [l.icd10 for l in coder_set.lines]
        p, sec = qa_rules.count_errors(coder_codes, [i["code"] for i in items])
        sc = qa_rules.score(p, sec)
        coder_name = visit.coded_by or coder_set.created_by
        s.add(QAReview(agency_id=visit.agency_id, visit_id=visit.id, coder_name=coder_name, reviewer=ctx.user.name,
                       primary_errors=p, secondary_errors=sec, score=sc, feedback=(f.get("feedback") or "").strip()))
        transition(s, visit, Status.WRITING_TO_EMR, f.get("version"))
        visit.qa_by = ctx.user.name
        log(s, visit, ctx.actor, "qa_scored", f"QA score {sc} ({p} primary, {sec} secondary error(s)).",
            {"score": sc})
        log(s, visit, ctx.actor, "qa_done", "QA complete — writing codes to EMR.")
        enqueue(s, visit, "emr_write")
    jobs.wake()
    flash(request, f"QA submitted (score {sc}). Writing to EMR…")
    return to_chart(visit_id)


@router.post("/visits/{visit_id}/emr/retry")
@guard
async def emr_retry(request: Request, visit_id: int):
    f = await form(request)
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.CODER, Role.QA)
        visit = load_visit(s, ctx, visit_id, write=True)
        transition(s, visit, Status.WRITING_TO_EMR, f.get("version"))
        log(s, visit, ctx.actor, "emr_retry", "EMR write retried.")
        enqueue(s, visit, "emr_write")
    jobs.wake()
    flash(request, "Retrying EMR write…")
    return to_chart(visit_id)


@router.get("/visits/{visit_id}/export.{fmt}")
def export(request: Request, visit_id: int, fmt: str):
    with db.session_scope() as s:
        ctx = current(request, s)
        visit = load_visit(s, ctx, visit_id)
        if visit.status != Status.READY_TO_BILL:
            raise HTTPException(404, "Export is available once the chart is ready to bill.")
        cs = final_code_set(s, visit)
        rows = [{"position": l.position + 1, "role": "primary" if l.position == 0 else "secondary", "icd10": l.icd10,
                 "description": l.description, "symptom_rating": l.symptom_rating} for l in cs.lines]
        meta = {"patient": visit.patient.name, "mrn": visit.patient.mrn, "visit_type": visit.visit_type,
                "soc_date": visit.soc_date.isoformat()}
    fname = f"codes-{meta['mrn'] or visit_id}"
    if fmt == "json":
        return Response(json.dumps({**meta, "codes": rows}, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{fname}.json"'})
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=["patient", "mrn", "visit_type", "soc_date", "position", "role", "icd10",
                                            "description", "symptom_rating"])
        w.writeheader()
        for r in rows:
            w.writerow({**meta, **r})
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{fname}.csv"'})
    raise HTTPException(404)


@router.get("/documents/{doc_id}")
def document(request: Request, doc_id: int):
    with db.session_scope() as s:
        ctx = current(request, s)
        d = s.get(Document, doc_id)
        if not d:
            raise HTTPException(404)
        load_visit(s, ctx, d.visit_id)
        if d.mime == "application/pdf" and d.data:
            return Response(d.data, media_type="application/pdf",
                            headers={"Content-Disposition": f'inline; filename="{d.filename or "document.pdf"}"'})
        return Response(d.text or "", media_type="text/plain; charset=utf-8")


# ------------------------------------------------------------------ queues
def _queue(request: Request, role: str, status: str, title: str):
    with db.session_scope() as s:
        ctx = current(request, s)
        p = list_params(request)
        visits = s.scalars(select(Visit).where(Visit.agency_id == ctx.agency_id)).all()
        clocks = clocks_for(s, visits)
        in_queue = [v for v in visits if v.status == status]
        if p["tab"] == "all":
            res = filter_sort_page(visits, clocks, p, default_sort="received", default_dir="desc")
        else:
            res = filter_sort_page(in_queue, clocks, {**p, "status": ""}, default_sort="tat")
        return render(request, "queue.html", {"ctx": ctx, "res": res, "clocks": clocks, "title": title, "p": p,
                                              "queue_role": role, "queue_count": len(in_queue), "total": len(visits),
                                              "branches": _branch_names(s, [ctx.agency_id])})


@router.get("/coder", response_class=HTMLResponse)
def coder_queue(request: Request):
    return _queue(request, Role.CODER, Status.CODER_REVIEW, "Coder queue")


@router.get("/qa", response_class=HTMLResponse)
def qa_queue(request: Request):
    return _queue(request, Role.QA, Status.QA_REVIEW, "QA queue")


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request):
    with db.session_scope() as s:
        ctx = current(request, s)
        m = metrics(s, [ctx.agency_id], per_coder=ctx.role in (Role.QA, Role.MANAGER))
        trend = weekly_qa(s, [ctx.agency_id], per_coder=ctx.role in (Role.QA, Role.MANAGER))
        return render(request, "dashboard.html", {"ctx": ctx, "m": m, "trend": trend,
                                                  "scope": s.get(Agency, ctx.agency_id).name})


@router.get("/manager", response_class=HTMLResponse)
def manager(request: Request):
    with db.session_scope() as s:
        ctx = current(request, s)
        require_role(ctx, Role.MANAGER)
        p = list_params(request)
        ags = agencies(s)
        ids = [int(p["agency"])] if p["agency"].isdigit() else [a.id for a in ags]
        m = metrics(s, ids, per_coder=True)
        trend = weekly_qa(s, ids)
        per_agency = {a.id: metrics(s, [a.id]) for a in ags}
        visits = s.scalars(select(Visit).where(Visit.agency_id.in_([a.id for a in ags]))).all()
        clocks = clocks_for(s, visits)
        res = filter_sort_page(visits, clocks, p, default_sort="tat")
        return render(request, "manager.html", {"ctx": ctx, "m": m, "agencies": ags, "p": p, "trend": trend,
                                                "per_agency": per_agency, "res": res, "clocks": clocks,
                                                "agency_names": {a.id: a.name for a in ags},
                                                "branches": _branch_names(s, [a.id for a in ags])})


# ------------------------------------------------------------------ sandbox
@router.post("/reset")
async def reset(request: Request):
    with db.session_scope() as s:
        ctx = current(request, s)
        if ctx.is_manager:
            raise HTTPException(403, "Reset isn't available in the Manager view.")
        aid, actor = ctx.agency_id, ctx.actor
    reset_agency(aid, actor)
    flash(request, "Your demo data was reset. Other testers were not affected.")
    return RedirectResponse(HOME.get(request.session.get("role"), "/"), status_code=303)


@router.post("/settings/emr-failure")
async def toggle_emr_failure(request: Request):
    with db.session_scope() as s:
        ctx = current(request, s)
        if ctx.is_manager:
            raise HTTPException(403, "The Manager view is read-only.")
        a = s.get(Agency, ctx.agency_id)
        a.simulate_emr_failure = not a.simulate_emr_failure
        on = a.simulate_emr_failure
    flash(request, f"Simulate EMR failure is now {'ON' if on else 'OFF'}.", "warn" if on else "ok")
    return back(request)


@router.get("/samples/signed-f2f.pdf")
def sample_f2f(request: Request):
    with db.session_scope() as s:
        current(request, s)
    _, pdf = sample_signed_f2f()
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="signed-f2f-walter-hensley.pdf"'})


@router.get("/samples/nurse-notes.txt")
def sample_nurse(request: Request):
    with db.session_scope() as s:
        current(request, s)
    return Response(content.V4_NURSE_SAMPLE, media_type="text/plain; charset=utf-8")
