"""Closes the gaps found in the step-by-step review: rejections, hold edge cases, QA blocks, role checks."""
import json

from sqlalchemy import select

from app import config, db
from app.models import Document, Hold, Status, User, Visit
from app.views import chart_context
from tests.conftest import login, role


def mo():
    with db.session_scope() as s:
        return s.scalar(select(User).where(User.key == "mo"))


def vis(key):
    with db.session_scope() as s:
        v = s.scalar(select(Visit).where(Visit.agency_id == mo().agency_id, Visit.seed_key == key))
        return v.id, v.version


def st(vid):
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        return v.status, v.version


def branch():
    from app.models import Branch
    with db.session_scope() as s:
        return s.scalar(select(Branch.id).where(Branch.agency_id == mo().agency_id))


def cj(*codes):
    return json.dumps([{"code": c} for c in codes])


def new_visit(client, physician_text="", name="Gap Test", **files):
    data = {"patient_id": "new", "patient_name": name, "visit_type": "SOC", "soc_date": "2026-11-20",
            "nurse_name": "N Nurse", "branch_id": branch(), "physician_text": physician_text}
    r = client.post("/agency/visits", data=data, files=files or None)
    loc = r.headers["location"]
    return int(loc.rsplit("/", 1)[1]) if loc.startswith("/visits/") else None


# ---------------------------------------------------------------- Step 1
def test_nurse_notes_cannot_be_resubmitted_after_lock(client, drain):
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40, "nurse_name": "N"})
    drain()
    _, ver = st(vid)
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "changed " * 10, "nurse_name": "N"})
    with db.session_scope() as s:
        notes = s.scalars(select(Document).where(Document.visit_id == vid, Document.kind == "nurse_note")).all()
        assert len(notes) == 1 and notes[0].text == "x" * 40
    assert "locked" in client.get(f"/visits/{vid}").text


def test_non_pdf_upload_rejected_and_nothing_created(client):
    login(client)
    vid = new_visit(client, name="Not A Pdf", physician_file=("note.docx", b"PK\x03\x04 not a pdf", "application/octet-stream"))
    assert vid is None
    with db.session_scope() as s:
        assert s.scalar(select(Visit).join(Visit.patient).where(Visit.patient.has(name="Not A Pdf"))) is None
    assert "is not a PDF" in client.get("/agency/visits/new").text


def test_upload_over_10mb_rejected(client):
    login(client)
    big = b"%PDF-1.4\n" + b"0" * (config.MAX_UPLOAD_BYTES + 1)
    assert new_visit(client, name="Too Big", physician_file=("big.pdf", big, "application/pdf")) is None
    assert "larger than 10 MB" in client.get("/agency/visits/new").text


def test_documents_cannot_be_added_after_submit(client):
    login(client)
    vid, _ = vis("v1")                                    # already submitted (coder review)
    client.post(f"/visits/{vid}/documents", data={"physician_text": "late addendum"})
    with db.session_scope() as s:
        assert not s.scalars(select(Document).where(Document.visit_id == vid, Document.text == "late addendum")).all()


def test_document_can_be_added_before_submit(client):
    login(client)
    vid, _ = vis("v4")
    client.post(f"/visits/{vid}/documents", data={"physician_text": "Referral note"})
    with db.session_scope() as s:
        assert s.scalars(select(Document).where(Document.visit_id == vid, Document.text == "Referral note")).all()


# ---------------------------------------------------------------- Step 2
def test_several_hard_stops_make_one_hold_with_every_item(client, drain):
    login(client)
    note = "Physician: Dr Nobody\nPatient seen.\nPhysician signature: ______________"
    vid = new_visit(client, physician_text=note, name="Many Stops")
    _, ver = st(vid)
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "y" * 40, "nurse_name": "N"})
    drain()
    assert st(vid)[0] == Status.ON_HOLD
    with db.session_scope() as s:
        holds = s.scalars(select(Hold).where(Hold.visit_id == vid)).all()
        assert len(holds) == 1 and holds[0].source == "AI"
        reasons = {i.reason for i in holds[0].items}
        assert reasons == {"PRIMARY_DX_MISSING", "HOME_CARE_NOT_RECOMMENDED", "F2F_NOT_SIGNED", "F2F_OUT_OF_WINDOW"}
        assert all(i.note for i in holds[0].items)


# ---------------------------------------------------------------- Step 4
def test_approve_with_empty_list_blocked(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": "[]"})
    assert st(vid)[0] == Status.CODER_REVIEW


def test_invalid_code_blocks_approve(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42", "NOTACODE")})
    assert st(vid)[0] == Status.CODER_REVIEW


# ---------------------------------------------------------------- Step 5
def test_invalid_hold_reason_rejected(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps([{"reason": "MADE_UP", "note": "x"}])})
    assert st(vid)[0] == Status.CODER_REVIEW


def test_hold_with_no_items_rejected(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": "[]"})
    assert st(vid)[0] == Status.CODER_REVIEW


def test_second_hold_while_one_is_open_rejected(client):
    login(client)
    vid, ver = vis("v3")                                    # already on hold (automatic)
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    with db.session_scope() as s:
        assert len(s.scalars(select(Hold).where(Hold.visit_id == vid)).all()) == 1


def test_hold_age_alert_after_two_business_days(client):
    login(client)
    v3, _ = vis("v3")                                       # seeded hold ~52 business hours old
    with db.session_scope() as s:
        ctx = chart_context(s, s.get(Visit, v3), "AGENCY")
        assert ctx["hold_age_h"] > config.HOLD_AGE_ALERT_HOURS and ctx["hold_age_alert"]
    assert "over 2 business days" in client.get(f"/visits/{v3}").text
    v1, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{v1}/hold", data={"version": ver, "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    with db.session_scope() as s:
        assert chart_context(s, s.get(Visit, v1), "AGENCY")["hold_age_alert"] is False    # brand-new hold


# ---------------------------------------------------------------- Step 6
def test_response_that_does_not_fix_the_problem_goes_back_on_hold(client, drain):
    login(client)
    vid, ver = vis("v3")                                    # F2F unsigned
    client.post(f"/visits/{vid}/hold/resolve", data={"version": ver, "note": "Doctor will sign next week"})
    assert st(vid)[0] == Status.PROCESSING
    drain()
    assert st(vid)[0] == Status.ON_HOLD                     # still unsigned -> new automatic hold
    with db.session_scope() as s:
        holds = s.scalars(select(Hold).where(Hold.visit_id == vid).order_by(Hold.id)).all()
        assert [h.status for h in holds] == ["resolved", "open"]
        assert [i.reason for i in holds[1].items] == ["F2F_NOT_SIGNED"]
        steps = {x["n"]: x for x in chart_context(s, s.get(Visit, vid), "AGENCY")["steps"]}
        assert steps[5]["state"] == "hold" and steps[5]["count"] == 2


def test_clock_paused_again_after_second_hold(client, drain):
    login(client)
    vid, ver = vis("v3")
    client.post(f"/visits/{vid}/hold/resolve", data={"version": ver, "note": "not yet"})
    drain()
    with db.session_scope() as s:
        ctx = chart_context(s, s.get(Visit, vid), "AGENCY")
        assert ctx["clock"].state == "paused" and len(ctx["tat_bd"].holds) == 2 and ctx["tat_bd"].balanced


# ---------------------------------------------------------------- Step 7
def test_recode_shows_previous_coder_codes(client, drain):
    login(client)
    vid, ver = vis("v2")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": cj("L89.153", "J44.9")})
    _, ver = st(vid)
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps(
        [{"reason": "PHYSICIAN_CONFIRMATION", "note": "Confirm COPD"}])})
    role(client, "AGENCY")
    client.post(f"/visits/{vid}/hold/resolve", data={"version": st(vid)[1], "response_text": "COPD confirmed active."})
    drain()
    role(client, "CODER")
    page = client.get(f"/visits/{vid}").text
    assert "Your codes before the hold" in page and "J44.9" in page and "Step 7 · Re-code" in page


# ---------------------------------------------------------------- Step 8
def _to_qa(client, codes=("E11.42", "J44.9")):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj(*codes)})
    role(client, "QA")
    return vid


def test_qa_blocked_by_unacceptable_primary(client):
    vid = _to_qa(client)
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "codes_json": cj("R26.89", "E11.42")})
    assert st(vid)[0] == Status.QA_REVIEW


def test_qa_draft_save_keeps_status_and_codes(client):
    vid = _to_qa(client)
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "save", "codes_json": cj("E11.42", "J44.9", "Z79.4")})
    assert st(vid)[0] == Status.QA_REVIEW
    with db.session_scope() as s:
        assert [c["code"] for c in chart_context(s, s.get(Visit, vid), "QA")["qa_codes"]] == ["E11.42", "J44.9", "Z79.4"]


def test_only_qa_can_submit_qa(client):
    vid = _to_qa(client)
    role(client, "CODER")
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "codes_json": cj("E11.42")})
    assert st(vid)[0] == Status.QA_REVIEW


# ---------------------------------------------------------------- Step 9
def test_only_coder_or_qa_can_retry_emr(client, drain):
    vid = _to_qa(client)
    client.post("/settings/emr-failure")
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "codes_json": cj("E11.42")})
    drain()
    assert st(vid)[0] == Status.EMR_WRITE_FAILED
    role(client, "AGENCY")
    client.post(f"/visits/{vid}/emr/retry", data={"version": st(vid)[1]})
    assert st(vid)[0] == Status.EMR_WRITE_FAILED
