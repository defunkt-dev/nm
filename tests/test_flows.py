import json

from sqlalchemy import select

from app import db
from app.models import Agency, Branch, CodeSet, Hold, QAReview, Status, User, Visit
from app.seed.seed import sample_signed_f2f
from tests.conftest import login, role


def visit_by_key(key, user="mo"):
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == user))
        v = s.scalar(select(Visit).where(Visit.agency_id == u.agency_id, Visit.seed_key == key))
        return v.id, v.version, v.status


def branch_id(user="mo"):
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == user))
        return s.scalar(select(Branch.id).where(Branch.agency_id == u.agency_id))


def status(vid):
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        return v.status, v.version


def codes_json(*codes):
    return json.dumps([{"code": c} for c in codes])


def test_seed_states(client):
    login(client)
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == "mo"))
        assert u.agency.name == "Sunrise Home Health"
        hist = s.scalars(select(Visit).where(Visit.agency_id == u.agency_id, Visit.seed_key == "hist")).all()
        assert len(hist) == 18 and all(v.status == Status.READY_TO_BILL and v.coded_by and v.qa_by for v in hist)
    assert visit_by_key("v1")[2] == Status.CODER_REVIEW
    assert visit_by_key("v2")[2] == Status.CODER_REVIEW
    assert visit_by_key("v3")[2] == Status.ON_HOLD
    assert visit_by_key("v4")[2] == Status.AWAITING_NURSE_NOTES


def test_visit1_to_ready_to_bill(client, drain):
    login(client)
    vid, ver, _ = visit_by_key("v1")
    role(client, "CODER")
    r = client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve",
                                                   "codes_json": codes_json("E11.42", "J44.9", "E78.5", "Z79.4")})
    assert r.status_code == 303
    st, ver = status(vid)
    assert st == Status.QA_REVIEW
    role(client, "QA")
    # QA adds a missed code -> 1 secondary error -> score 98
    r = client.post(f"/visits/{vid}/qa", data={"version": ver, "action": "submit", "feedback": "missed I10",
                                               "codes_json": codes_json("E11.42", "J44.9", "E78.5", "Z79.4", "I10")})
    assert status(vid)[0] == Status.WRITING_TO_EMR
    drain()
    assert status(vid)[0] == Status.READY_TO_BILL
    with db.session_scope() as s:
        q = s.scalar(select(QAReview).where(QAReview.visit_id == vid))
        assert (q.primary_errors, q.secondary_errors, q.score) == (0, 1, 98)
    r = client.get(f"/visits/{vid}/export.csv")
    assert r.status_code == 200 and "E11.42" in r.text
    role(client, "AGENCY")
    page = client.get(f"/visits/{vid}").text
    assert "ready to bill" in page.lower() and "QA score" not in page   # agency doesn't see QA detail


def test_unpayable_primary_blocks_approve(client):
    login(client)
    vid, ver, _ = visit_by_key("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve",
                                              "codes_json": codes_json("R26.89", "E11.42")})
    assert status(vid)[0] == Status.CODER_REVIEW   # blocked, saved only


def test_visit3_hold_resolve_recode(client, drain):
    login(client)
    vid, ver, st = visit_by_key("v3")
    assert st == Status.ON_HOLD
    role(client, "AGENCY")
    # submit with nothing is rejected
    client.post(f"/visits/{vid}/hold/resolve", data={"version": ver})
    assert status(vid)[0] == Status.ON_HOLD
    _, pdf = sample_signed_f2f()
    r = client.post(f"/visits/{vid}/hold/resolve", data={"version": ver, "note": "signed copy"},
                    files={"files": ("signed.pdf", pdf, "application/pdf")})
    assert r.status_code == 303
    assert status(vid)[0] == Status.PROCESSING
    drain()
    st, ver = status(vid)
    assert st == Status.CODER_REVIEW
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert v.recode is True                       # back from a hold → Re-code badge (R-HOLD-12)
        h = s.scalar(select(Hold).where(Hold.visit_id == vid))
        assert h.status == "resolved"
    role(client, "CODER")
    queue_row = client.get("/coder").text.split("Walter Hensley", 1)[1].split("</tr>", 1)[0]
    assert "Re-code" in queue_row


def test_coder_hold_then_recode_flag(client, drain):
    login(client)
    vid, ver, _ = visit_by_key("v2")
    role(client, "CODER")
    items = json.dumps([{"reason": "PHYSICIAN_CONFIRMATION", "note": "Confirm COPD", "code_ref": "COPD"}])
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": items})
    st, ver = status(vid)
    assert st == Status.ON_HOLD
    role(client, "AGENCY")
    client.post(f"/visits/{vid}/hold/resolve", data={"version": ver, "response_text": "Physician confirms COPD is active."})
    drain()
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert v.status == Status.CODER_REVIEW and v.recode is True


def test_hold_requires_note(client):
    login(client)
    vid, ver, _ = visit_by_key("v2")
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps([{"reason": "OTHER", "note": ""}])})
    assert status(vid)[0] == Status.CODER_REVIEW


def test_visit4_nurse_submit(client, drain):
    login(client)
    vid, ver, _ = visit_by_key("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "too short",
                                              "nurse_name": "Jordan Pike, RN"})
    assert status(vid)[0] == Status.AWAITING_NURSE_NOTES
    notes = client.get("/samples/nurse-notes.txt").text
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "draft", "notes": notes})
    st, ver = status(vid)
    assert st == Status.AWAITING_NURSE_NOTES
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": notes,
                                              "nurse_name": "Jordan Pike, RN"})
    assert status(vid)[0] == Status.PROCESSING
    drain()
    assert status(vid)[0] == Status.CODER_REVIEW


def test_missing_physician_note_hard_stop(client, drain):
    login(client)
    r = client.post("/agency/visits", data={"patient_id": "new", "patient_name": "Test Person", "visit_type": "SOC",
                                            "soc_date": "2026-11-30", "nurse_name": "N",
                                            "branch_id": branch_id()})
    vid = int(r.headers["location"].rsplit("/", 1)[1])
    st, ver = status(vid)
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40, "nurse_name": "N"})
    drain()
    assert status(vid)[0] == Status.ON_HOLD
    with db.session_scope() as s:
        h = s.scalar(select(Hold).where(Hold.visit_id == vid))
        assert [i.reason for i in h.items] == ["PHYSICIAN_NOTE_MISSING"]


def test_duplicate_visit_redirects_to_existing(client):
    login(client)
    data = {"patient_id": "new", "patient_name": "Dup Person", "visit_type": "SOC", "soc_date": "2026-11-30",
            "branch_id": branch_id()}
    r1 = client.post("/agency/visits", data=data)
    vid = r1.headers["location"]
    with db.session_scope() as s:
        pid = s.scalar(select(Visit).where(Visit.id == int(vid.rsplit("/", 1)[1]))).patient_id
    r2 = client.post("/agency/visits", data={**data, "patient_id": str(pid)})
    assert r2.headers["location"] == vid


def test_emr_failure_and_retry(client, drain):
    login(client)
    vid, ver, _ = visit_by_key("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": codes_json("E11.42")})
    client.post("/settings/emr-failure")
    role(client, "QA")
    _, ver = status(vid)
    client.post(f"/visits/{vid}/qa", data={"version": ver, "action": "submit", "codes_json": codes_json("E11.42")})
    drain()
    st, ver = status(vid)
    assert st == Status.EMR_WRITE_FAILED
    client.post("/settings/emr-failure")
    client.post(f"/visits/{vid}/emr/retry", data={"version": ver})
    drain()
    assert status(vid)[0] == Status.READY_TO_BILL


def test_stale_version_rejected(client):
    login(client)
    vid, ver, _ = visit_by_key("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": codes_json("E11.42")})
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": codes_json("E11.42")})
    assert status(vid)[0] == Status.CODER_REVIEW   # second action used an old version


def test_reset_only_affects_own_sandbox(client):
    login(client, "mo")
    mo_v1, ver, _ = visit_by_key("v1", "mo")
    kit_v1 = visit_by_key("v1", "kit")[0]
    role(client, "CODER")
    client.post(f"/visits/{mo_v1}/codes", data={"version": ver, "action": "approve", "codes_json": codes_json("E11.42")})
    assert status(mo_v1)[0] == Status.QA_REVIEW
    client.post("/reset")
    assert visit_by_key("v1", "mo")[2] == Status.CODER_REVIEW
    assert status(kit_v1)[0] == Status.CODER_REVIEW
    with db.session_scope() as s:
        assert s.get(Visit, kit_v1) is not None


def test_auto_fields_filled(client, drain):
    login(client)
    vid, ver, _ = visit_by_key("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": codes_json("E11.42")})
    role(client, "QA")
    _, ver = status(vid)
    client.post(f"/visits/{vid}/qa", data={"version": ver, "action": "submit", "codes_json": codes_json("E11.42")})
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert v.coded_by == "Mo" and v.qa_by == "Mo" and v.received_at is not None


def test_branch_required_on_new_visit(client):
    login(client)
    r = client.post("/agency/visits", data={"patient_id": "new", "patient_name": "No Branch", "visit_type": "SOC",
                                            "soc_date": "2026-11-30"})
    assert r.headers["location"] != "/visits/"  # bounced back, not created
    with db.session_scope() as s:
        assert s.scalar(select(Visit).join(Visit.patient).where(Visit.patient.has(name="No Branch"))) is None


def test_list_search_filter_sort_paginate(client):
    login(client)
    r = client.get("/agency?tab=all")
    assert "Showing 1–22 of 22" in r.text
    r = client.get("/agency?tab=all&status=ON_HOLD")
    assert "Walter Hensley" in r.text and "Showing 1–1 of 1" in r.text
    r = client.get("/agency?tab=all&q=hensley")
    assert "Showing 1–1 of 1" in r.text
    r = client.get("/agency?tab=all&branch=Huntsville")
    assert "Huntsville" in r.text
    role(client, "MANAGER")
    r = client.get("/manager")
    assert "of 110" in r.text and "›" in r.text           # 5 agencies x 22 charts, paginated
    r = client.get("/manager?page=5")
    assert "Showing 101–110 of 110" in r.text
    r = client.get("/manager?sort=patient&dir=desc")
    assert r.status_code == 200


def test_weekly_trend_on_dashboard(client):
    login(client)
    role(client, "QA")
    r = client.get("/dashboard")
    assert "Weekly QA accuracy" in r.text and "Tom Alvarez" in r.text
    role(client, "AGENCY")
    r = client.get("/dashboard")
    assert "Weekly QA accuracy" in r.text and "Tom Alvarez" not in r.text   # per-coder is internal only


def test_hold_shows_branch_contact(client):
    login(client)
    vid, _, _ = visit_by_key("v3")
    r = client.get(f"/visits/{vid}")
    assert "branch · contact" in r.text


def test_stepper_states(client, drain):
    from app.views import chart_context
    login(client)
    def states(vid):
        with db.session_scope() as s:
            return {x["n"]: x["state"] for x in chart_context(s, s.get(Visit, vid), "CODER")["steps"]}
    v3, ver, _ = visit_by_key("v3")
    st = states(v3)
    assert st[2] == "done" and st[3] == "bypassed" and st[5] == "hold" and st[8] == "upcoming"
    v2, ver2, _ = visit_by_key("v2")
    role(client, "CODER")
    client.post(f"/visits/{v2}/hold", data={"version": ver2, "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    role(client, "AGENCY")
    client.post(f"/visits/{v2}/hold/resolve", data={"version": status(v2)[1], "note": "done"})
    drain()
    st = states(v2)
    assert st[4] == "done" and st[5] == "done" and st[6] == "done" and st[7] == "current"
    v1, ver1, _ = visit_by_key("v1")
    assert states(v1)[5] == "optional"
