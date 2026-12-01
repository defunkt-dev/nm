"""Strict versions of checks the independent review found weak or partial: exact values, boundaries, every route."""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import config, db, tat
from app.models import (AIRun, Branch, CheckResult, CodeSet, Document, Event, Hold, Job, Patient, QAReview, Status,
                        User, Visit, utcnow)
from app.views import chart_context
from tests.conftest import login, role
from tests.test_gaps import branch, cj, mo, new_visit, st, vis

ROOT = Path(__file__).resolve().parent.parent


def coder_codes(vid):
    with db.session_scope() as s:
        return [c["code"] for c in chart_context(s, s.get(Visit, vid), "CODER")["coder_codes"]]


def events(vid):
    with db.session_scope() as s:
        return s.scalars(select(Event).where(Event.visit_id == vid).order_by(Event.id)).all()


# ================================================================ AI re-check, re-code, reset (R-HOLD-11, R-CODER-08,
# R-RESET-04, R-SEED-04, R-STEP3-06)
def test_hold_response_rechecks_all_documents_and_resumes_clock(client, drain, monkeypatch):
    from app.ai import standin
    seen = []
    orig = standin.StandInProvider.extract_f2f
    monkeypatch.setattr(standin.StandInProvider, "extract_f2f",
                        lambda self, docs, *a: (seen.append([d.title for d in docs]), orig(self, docs, *a))[1])
    login(client)
    vid, ver = vis("v3")
    client.post(f"/visits/{vid}/hold/resolve", data={"version": ver, "response_text": "Electronically signed by Marcus Feld, MD on 11/30/2026"})
    drain()
    assert seen[-1] == ["Physician order & F2F", "Hold response (text)"]            # original + new, oldest first
    clocks = [e.clock for e in events(vid) if e.clock]
    assert clocks[-2:] == ["pause", "resume"] and st(vid)[0] == Status.CODER_REVIEW


def test_recode_working_list_is_new_ai_suggestion_and_previous_list_kept(client, drain):
    login(client)
    vid, ver = vis("v2")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": cj("L89.153", "J44.9")})
    client.post(f"/visits/{vid}/hold", data={"version": st(vid)[1], "items_json": json.dumps(
        [{"reason": "PHYSICIAN_CONFIRMATION", "note": "Confirm COPD"}])})
    role(client, "AGENCY")
    client.post(f"/visits/{vid}/hold/resolve", data={"version": st(vid)[1], "response_text": "Confirmed."})
    drain()
    with db.session_scope() as s:
        ctx = chart_context(s, s.get(Visit, vid), "CODER")
        latest_ai = [c["code"] for c in ctx["ai_codes"]]
        assert [c["code"] for c in ctx["working"]] == latest_ai
        assert [c["code"] for c in ctx["prev_codes"]] == ["L89.153", "J44.9"]


def test_reset_makes_no_ai_calls_and_loads_saved_claude_results(client, monkeypatch):
    import app.pipeline as pipeline
    from app.ai import claude, standin
    calls = []
    monkeypatch.setattr(pipeline, "run_ai", lambda *a, **k: calls.append("run_ai"))
    for cls in (standin.StandInProvider, claude.ClaudeProvider):
        monkeypatch.setattr(cls, "extract_f2f", lambda *a, **k: calls.append("f2f"))
        monkeypatch.setattr(cls, "suggest_codes", lambda *a, **k: calls.append("codes"))
    login(client)
    assert client.post("/reset").status_code == 303
    assert calls == []
    with db.session_scope() as s:
        for key in ("v1", "v2", "v3"):
            v = s.scalar(select(Visit).where(Visit.agency_id == mo().agency_id, Visit.seed_key == key))
            runs = s.scalars(select(AIRun).where(AIRun.visit_id == v.id)).all()
            assert runs and all(r.provider == "claude" for r in runs), key


def test_descriptions_equal_official_code_list(client, drain):
    from app.codes_ref import lookup
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        codes = chart_context(s, s.get(Visit, vid), "CODER")["ai_codes"]
    assert codes and all(c["description"] == lookup(c["code"]).description for c in codes)


# ================================================================ coder approve / QA submit (R-CODER-06, R-STEP3-12,
# R-QA-09, R-QA-10, R-STATE-05, R-STATE-04)
def test_missing_code_list_leaves_coder_codes_unchanged_in_db(client):
    login(client)
    vid, ver = vis("v1")
    before = coder_codes(vid)
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve"})
    assert coder_codes(vid) == before and before


def test_warnings_do_not_block_approve(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("I50.9", "I10")})
    assert st(vid)[0] == Status.QA_REVIEW


def test_25_codes_allowed_26_blocked(client):
    from app.codes_ref import search
    many = [i.dotted for i in search("diabetes", limit=40, primary_only=True)]
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj(*many[:26])})
    assert st(vid)[0] == Status.CODER_REVIEW
    client.post(f"/visits/{vid}/codes", data={"version": st(vid)[1], "action": "approve", "codes_json": cj(*many[:25])})
    assert st(vid)[0] == Status.QA_REVIEW


def _in_qa(client, codes=("E11.42", "J44.9")):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj(*codes)})
    role(client, "QA")
    return vid


@pytest.mark.parametrize("codes", [(), ("E11.42", "NOTACODE")])
def test_qa_submit_blocked_like_coder_approve(client, codes):
    vid = _in_qa(client)
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "codes_json": cj(*codes)})
    assert st(vid)[0] == Status.QA_REVIEW


def test_qa_role_cannot_place_hold_even_on_coder_review_chart(client):
    login(client)
    vid, ver = vis("v1")                                     # CODER_REVIEW: the state machine would allow a hold
    role(client, "QA")
    r = client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    assert r.status_code == 403 and st(vid)[0] == Status.CODER_REVIEW


def test_one_open_hold_rule_itself(client):
    login(client)
    vid, ver = vis("v1")
    with db.session_scope() as s:                            # inject an open hold while the chart is still in CODER_REVIEW
        s.add(Hold(agency_id=mo().agency_id, visit_id=vid, source="CODER", status="open"))
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    with db.session_scope() as s:
        assert len(s.scalars(select(Hold).where(Hold.visit_id == vid)).all()) == 1
    assert "already has an open hold" in client.get(f"/visits/{vid}").text


def test_stale_page_message_shown(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": cj("E11.42")})
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42")})
    assert "This chart changed since you opened it" in client.get(f"/visits/{vid}").text


# ================================================================ QA scoring and visibility (R-QA-02/03/05/06/07/11, R-CODER-12/13)
def test_wrong_primary_replaced_counts_as_one_primary_error():
    from app.rules.qa import count_errors, score
    assert count_errors(["I50.9"], ["I11.0"]) == (1, 0)
    assert count_errors(["I50.9", "E11.9"], ["I11.0", "E11.9"]) == (1, 0)
    assert score(1, 0) == 90


def test_low_score_shown_red_and_agency_sees_no_qa_detail(client, drain):
    vid = _in_qa(client, ("E11.42", "J44.9"))
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "feedback": "Wrong primary",
                                           "codes_json": json.dumps([{"code": "J44.9", "qa_comment": "COPD is the focus"},
                                                                     {"code": "E11.42"}])})
    drain()
    page = client.get(f"/visits/{vid}").text
    assert re.search(r'chip bg-rose-50 text-rose-700">QA score 90<', page)
    role(client, "AGENCY")
    page = client.get(f"/visits/{vid}").text
    for internal in ["QA score", "COPD is the focus", "Wrong primary", "✓ correct", "✗ changed by QA"]:
        assert internal not in page, internal


def test_qa_queue_sorted_most_urgent_first(client):
    login(client)
    role(client, "CODER")
    for key in ("v1", "v2"):                                 # v2 has less time left than v1
        vid, ver = vis(key)
        client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42" if key == "v1" else "L89.153")})
    role(client, "QA")
    queue = client.get("/qa").text.split("<tbody>", 1)[1]
    assert queue.index("Ruth Calloway") < queue.index("Harold Brennan")


def test_comparison_visible_during_qa_and_for_coder_and_manager_after(client, drain):
    vid = _in_qa(client)
    page = client.get(f"/visits/{vid}").text
    assert all(h in page for h in ["AI suggested", "<th>Coder</th>", "QA final"])
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "codes_json": cj("E11.42", "J44.9")})
    drain()
    for r in ("CODER", "MANAGER"):
        role(client, r)
        assert "AI vs final codes" in client.get(f"/visits/{vid}").text, r


def test_make_primary_fixes_list_only_acceptable_primaries():
    from app.rules.codes import evaluate
    f = next(f for f in evaluate(["R26.89", "Z79.4", "I50.9"]) if f.kind == "unpayable_primary")
    assert [x["code"] for x in f.fixes] == ["I50.9"]


def test_qa_has_code_check_with_make_primary(client):
    vid = _in_qa(client)
    r = client.post(f"/visits/{vid}/codes/check", json={"codes": ["R26.89", "E11.42"]}).json()
    fix = next(f for f in r["findings"] if f["kind"] == "unpayable_primary")["fixes"]
    assert fix == [{"action": "make_primary", "code": "E11.42", "label": "Type 2 diabetes mellitus with diabetic polyneuropathy"}]


# ================================================================ EMR (R-EMR-02/03)
def test_emr_details_retry_by_coder_manager_blocked_toggle_per_sandbox(client, drain):
    vid = _in_qa(client)
    client.post("/settings/emr-failure")                       # Mo's sandbox only
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "codes_json": cj("E11.42")})
    drain()
    page = client.get(f"/visits/{vid}").text
    assert "EMR rejected the update: connection timed out (simulated)" in page and "❌ Attempt 1" in page
    with db.session_scope() as s:
        kit = s.scalar(select(User).where(User.key == "kit"))
        from app.models import Agency
        assert s.get(Agency, kit.agency_id).simulate_emr_failure is False
    role(client, "MANAGER")
    assert client.post(f"/visits/{vid}/emr/retry", data={"version": st(vid)[1]}).status_code == 403
    role(client, "CODER")
    client.post("/settings/emr-failure")
    client.post(f"/visits/{vid}/emr/retry", data={"version": st(vid)[1]})
    drain()
    page = client.get(f"/visits/{vid}").text
    assert st(vid)[0] == Status.READY_TO_BILL and "✅ Attempt 2" in page and "Ready to bill" in page


# ================================================================ holds (R-HOLD-04/05/07/08/10/13, R-BRANCH-02)
def test_coder_hold_pauses_clock_and_stores_code_ref(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps(
        [{"reason": "DX_CLARIFICATION", "note": "Active or historical?", "code_ref": "J44.9"}])})
    with db.session_scope() as s:
        ctx = chart_context(s, s.get(Visit, vid), "CODER")
        assert ctx["clock"].state == "paused" and ctx["hold"].items[0].code_ref == "J44.9"
    assert events(vid)[-1].clock == "pause"


def test_ai_hold_note_states_the_exact_dates(client, drain):
    login(client)
    note = ("Primary diagnosis: Heart failure\nSecondary diagnoses:\n- Hypertension\n\nFace-to-face encounter date: 06/01/2026\n"
            "I recommend home health.\nElectronically signed by Dr X on 06/02/2026")
    vid = new_visit(client, physician_text=note, name="Old F2F")    # SOC 11/20/2026: F2F 172 days before
    client.post(f"/visits/{vid}/nurse", data={"version": st(vid)[1], "action": "submit", "notes": "y" * 40, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        item = s.scalar(select(Hold).where(Hold.visit_id == vid)).items[0]
    assert item.reason == "F2F_OUT_OF_WINDOW"
    assert "06/01/2026" in item.note and "11/20/2026" in item.note and "172 days before" in item.note


def test_hold_age_alert_threshold_exactly_two_business_days(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    from app.seed.seed import business_ago
    for hours, alert in [(47, False), (49, True)]:
        with db.session_scope() as s:
            s.scalar(select(Hold).where(Hold.visit_id == vid)).sent_at = business_ago(utcnow(), hours)
        with db.session_scope() as s:
            assert chart_context(s, s.get(Visit, vid), "AGENCY")["hold_age_alert"] is alert, hours


def test_multi_item_hold_shown_to_agency_and_resolved_in_one_submit(client, drain):
    login(client)
    vid = new_visit(client, physician_text="Physician: Dr X\nPhysician signature: ____", name="Items")
    client.post(f"/visits/{vid}/nurse", data={"version": st(vid)[1], "action": "submit", "notes": "y" * 40, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        items = s.scalar(select(Hold).where(Hold.visit_id == vid)).items
        notes = [i.note for i in items]
    assert len(items) >= 4
    page = client.get(f"/visits/{vid}").text
    assert all(n in page for n in notes)
    client.post(f"/visits/{vid}/hold/resolve", data={"version": st(vid)[1], "note": "see attached"})
    with db.session_scope() as s:
        assert s.scalars(select(Hold).where(Hold.visit_id == vid).order_by(Hold.id)).first().status == "resolved"


def test_hold_response_label_visible_to_coder_and_qa(client, drain):
    from app.pdfutil import make_pdf
    login(client)
    vid, ver = vis("v3")
    client.post(f"/visits/{vid}/hold/resolve", data={"version": ver},
                files={"files": ("signed-f2f.pdf", make_pdf("Electronically signed by Marcus Feld, MD on 11/30/2026"), "application/pdf")})
    drain()
    for r in ("CODER", "QA"):
        role(client, r)
        assert "Hold response: signed-f2f.pdf" in client.get(f"/visits/{vid}").text, r


def test_hold_shows_real_branch_and_contact(client):
    login(client)
    vid, _ = vis("v3")
    with db.session_scope() as s:
        b = s.get(Visit, vid).branch
        name, contact, phone = b.name, b.contact_name, b.contact_phone
    page = client.get(f"/visits/{vid}").text
    assert f"Sent to {name} branch · contact {contact} {phone}" in page


def test_branch_missing_rejected_with_message(client):
    login(client)
    r = client.post("/agency/visits", data={"patient_id": "new", "patient_name": "No Branch", "visit_type": "SOC",
                                            "soc_date": "2026-11-20"})
    assert not r.headers["location"].startswith("/visits/")
    assert "Choose a branch." in client.get("/agency/visits/new").text


# ================================================================ clock thresholds (R-TAT-06/07)
T0 = datetime(2026, 11, 23, 6, 0)   # Monday 00:00 CT


def _clock(hours):
    from types import SimpleNamespace as NS
    return tat.compute([NS(at=T0, clock="start", id=0)], T0 + timedelta(hours=hours))


def test_due_soon_and_overdue_exact_boundaries():
    assert not _clock(39.9).due_soon                     # 8.1h left
    assert _clock(40.0).due_soon                         # exactly 8h left → due soon
    assert _clock(48.0).due_soon and not _clock(48.0).overdue   # exactly 48h → not yet overdue
    assert _clock(48.1).overdue and not _clock(48.1).due_soon


def test_queue_rows_show_time_left_and_paused_state(client):
    login(client)
    role(client, "CODER")
    assert re.search(r"\d+h left", client.get("/coder").text)
    role(client, "AGENCY")
    row = client.get("/agency?tab=all").text.split("Walter Hensley", 1)[1].split("</tr>", 1)[0]
    assert "Paused" in row


# ================================================================ step 1 details (R-STEP1-01/02/04/05/08/10, R-AUTO-01)
def test_new_visit_stores_dob_mrn_physician(client):
    login(client)
    client.post("/agency/visits", data={"patient_id": "new", "patient_name": "Full Fields", "dob": "1944-02-03",
                                        "mrn": "MRN-9", "visit_type": "Recert", "soc_date": "2026-11-20",
                                        "physician_name": "Dr Who, MD", "nurse_name": "N", "branch_id": branch()})
    with db.session_scope() as s:
        v = s.scalar(select(Visit).join(Visit.patient).where(Visit.patient.has(name="Full Fields")))
        assert (v.patient.dob.isoformat(), v.patient.mrn, v.physician_name, v.visit_type) == \
               ("1944-02-03", "MRN-9", "Dr Who, MD", "Recert")


def test_existing_patient_can_get_a_new_visit(client):
    login(client)
    with db.session_scope() as s:
        pid = s.scalar(select(Patient).where(Patient.agency_id == mo().agency_id, Patient.name == "Harold Brennan")).id
    client.post("/agency/visits", data={"patient_id": str(pid), "visit_type": "Recert", "soc_date": "2027-01-15",
                                        "branch_id": branch()})
    with db.session_scope() as s:
        assert s.scalar(select(func.count(Visit.id)).where(Visit.patient_id == pid)) == 2


def test_duplicate_visit_message(client):
    login(client)
    data = {"patient_id": "new", "patient_name": "Dup Msg", "visit_type": "SOC", "soc_date": "2026-11-20", "branch_id": branch()}
    client.post("/agency/visits", data=data)
    with db.session_scope() as s:
        pid = s.scalar(select(Patient).where(Patient.name == "Dup Msg")).id
    r = client.post("/agency/visits", data={**data, "patient_id": str(pid)})
    assert "This visit already exists" in client.get(r.headers["location"]).text


def test_upload_limit_is_exactly_10_mb(client):
    login(client)
    limit = 10 * 1024 * 1024
    ok = b"%PDF-1.4\n" + b"0" * (limit - 9)
    assert len(ok) == limit
    assert new_visit(client, name="Exactly10", physician_file=("ok.pdf", ok, "application/pdf")) is not None
    assert new_visit(client, name="Over10", physician_file=("big.pdf", ok + b"0", "application/pdf")) is None


def test_nurse_notes_minimum_is_exactly_20_characters(client):
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 19, "nurse_name": "N"})
    assert st(vid)[0] == Status.AWAITING_NURSE_NOTES
    client.post(f"/visits/{vid}/nurse", data={"version": st(vid)[1], "action": "submit", "notes": "x" * 20, "nurse_name": "N"})
    assert st(vid)[0] == Status.PROCESSING


def test_draft_saved_without_starting_clock_and_received_time_set_on_submit(client):
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "draft", "notes": "half-written note"})
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert v.nurse_notes_draft == "half-written note" and v.received_at is None
    assert not [e for e in events(vid) if e.clock]
    t = utcnow()
    client.post(f"/visits/{vid}/nurse", data={"version": st(vid)[1], "action": "submit", "notes": "x" * 30, "nurse_name": "N"})
    with db.session_scope() as s:
        assert abs((s.get(Visit, vid).received_at - t).total_seconds()) < 5
    assert [e.clock for e in events(vid) if e.clock] == ["start"]


# ================================================================ step 2 rules (R-STEP2-03/07/09)
def test_c1_c2_messages_and_checks_for_every_visit_type():
    from datetime import date
    from app.rules.step2 import run_checks
    c1 = run_checks(None, False, date(2026, 11, 20), "SOC")
    assert [(c.code, c.outcome, c.hold_reason) for c in c1] == [("C1", "stop", "PHYSICIAN_NOTE_MISSING")]
    c2 = run_checks({"readable": False}, True, date(2026, 11, 20), "SOC")
    assert [(c.code, c.outcome) for c in c2] == [("C1", "pass"), ("C2", "stop")] and c2[1].hold_reason == "DOCUMENT_UNREADABLE"
    unsigned = {"readable": True, "signed": False, "primary_diagnosis": "HF", "secondary_diagnoses": [],
                "home_care_recommended": True, "f2f_date": None}
    for vtype in ("ROC", "Recert", "SCIC"):
        out = {c.code: c.outcome for c in run_checks(unsigned, True, date(2026, 11, 20), vtype)}
        assert out == {"C1": "pass", "C2": "pass", "C3": "pass", "C4": "pass", "C5": "stop", "C6": "pass", "C7": "warn"}, vtype


def test_step2_rows_show_name_icon_message_and_quote(client):
    login(client)
    role(client, "CODER")
    v3, _ = vis("v3")
    page = client.get(f"/visits/{v3}").text
    row = page.split("F2F signed and dated", 1)[1].split("</li>", 1)[0]
    before = page.split("F2F signed and dated", 1)[0][-200:]
    assert "⛔" in before and "is not signed" in row and "Physician signature" in row


# ================================================================ combination rules name the right code (R-STEP3-08)
@pytest.mark.parametrize("codes,expected", [(["I10", "I50.9"], "I11.0"), (["I10", "N18.30"], "I12.9"),
                                            (["I10", "I50.9", "N18.30"], "I13.0"), (["E11.9", "N18.30"], "E11.22")])
def test_combination_rules_suggest_exact_code(codes, expected):
    from app.rules.codes import evaluate
    f = next(f for f in evaluate(codes) if f.kind == "combination")
    assert f.fixes[0]["with"] == expected and expected in f.message


def test_second_pending_message_is_not_lost(client):
    """Regression: two messages queued before a page load must both be shown."""
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": cj("E11.42")})
    client.post(f"/visits/{vid}/codes", data={"version": st(vid)[1], "action": "save", "codes_json": cj("E11.42", "I10")})
    page = client.get(f"/visits/{vid}").text
    assert page.count("Saved.") == 2


# ================================================================ security sweep over every route (R-AUTH-06, R-TEN-02, R-ROLE-06)
PUBLIC = {("GET", "/login"), ("POST", "/login"), ("POST", "/logout"), ("GET", "/healthz")}


def _routes():
    from app.routes.web import router
    for r in router.routes:
        for m in sorted(r.methods - {"HEAD"}):
            yield m, r.path


def _fill(path, vid, doc=1):
    return path.replace("{visit_id}", str(vid)).replace("{doc_id}", str(doc)).replace("{fmt}", "json")


def test_every_non_public_route_requires_login(client):
    vid, _ = vis("v1")
    checked = 0
    for method, path in _routes():
        if (method, path) in PUBLIC:
            continue
        r = client.request(method, _fill(path, vid))
        assert (r.status_code == 303 and r.headers["location"] == "/login") or r.status_code == 401, (method, path, r.status_code)
        checked += 1
    assert checked >= 25


def test_no_public_api_docs(client):
    for path in ["/docs", "/redoc", "/openapi.json"]:
        assert client.get(path).status_code == 404


WRITES = [("POST", "/visits/{visit_id}/documents", {"physician_text": "x"}),
          ("POST", "/visits/{visit_id}/nurse", {"action": "submit", "notes": "x" * 30, "nurse_name": "N"}),
          ("POST", "/visits/{visit_id}/hold/resolve", {"note": "x"}),
          ("POST", "/visits/{visit_id}/codes", {"action": "approve", "codes_json": '[{"code":"E11.42"}]'}),
          ("POST", "/visits/{visit_id}/hold", {"items_json": '[{"reason":"OTHER","note":"x"}]'}),
          ("POST", "/visits/{visit_id}/qa", {"action": "submit", "codes_json": '[{"code":"E11.42"}]'}),
          ("POST", "/visits/{visit_id}/emr/retry", {})]
READS = ["/visits/{visit_id}", "/visits/{visit_id}/status.json", "/visits/{visit_id}/export.json"]


def _snapshot(s, vid):
    v = s.get(Visit, vid)
    return (v.status, v.version, s.scalar(select(func.count(Document.id)).where(Document.visit_id == vid)),
            s.scalar(select(func.count(Hold.id)).where(Hold.visit_id == vid)))


@pytest.mark.parametrize("acting_role", ["AGENCY", "CODER", "QA"])
def test_other_agencys_charts_unreachable_on_every_route(client, acting_role):
    with db.session_scope() as s:
        kit = s.scalar(select(User).where(User.key == "kit"))
        kit_visits = [v.id for v in s.scalars(select(Visit).where(Visit.agency_id == kit.agency_id, Visit.seed_key != "hist")).all()]
        kit_doc = s.scalar(select(Document.id).where(Document.agency_id == kit.agency_id))
        before = {vid: _snapshot(s, vid) for vid in kit_visits}
    login(client, "mo")
    role(client, acting_role)
    for vid in kit_visits:
        for path in READS:
            assert client.get(_fill(path, vid)).status_code in (403, 404), (path, vid)
        assert client.post(_fill("/visits/{visit_id}/codes/check", vid), json={"codes": ["I10"]}).status_code == 404
        for method, path, data in WRITES:
            r = client.request(method, _fill(path, vid), data={"version": 1, **data})
            assert r.status_code in (303, 403, 404), (path, r.status_code)
    assert client.get(f"/documents/{kit_doc}").status_code == 404
    with db.session_scope() as s:
        assert {vid: _snapshot(s, vid) for vid in kit_visits} == before          # nothing changed anywhere


def test_manager_every_write_refused_with_403(client):
    login(client)
    role(client, "MANAGER")
    vid, ver = vis("v1")
    for method, path, data in WRITES:
        r = client.request(method, _fill(path, vid), data={"version": ver, **data})
        assert r.status_code == 403, path
    for path in ["/reset", "/settings/emr-failure"]:
        assert client.post(path).status_code == 403
    assert "Reset demo data" not in client.get("/manager").text
    assert st(vid) == (Status.CODER_REVIEW, ver)


def test_wrong_role_gets_403_not_silent_success(client):
    login(client)
    vid, ver = vis("v1")
    r = client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42")})  # as Agency
    assert r.status_code == 403 and "Switch to Coder" in r.text


def test_session_cookie_secure_on_render():
    code = ("from fastapi.testclient import TestClient\nfrom app.main import app\n"
            "with TestClient(app, base_url='https://testserver', follow_redirects=False) as c:\n"
            "    r = c.post('/login', data={'email': 'mo@nestmed.demo', 'password': 'pw-mo'})\n"
            "    print(r.headers['set-cookie'].lower())")
    tmp = Path(os.environ["LOCAL_DATABASE_URL"].replace("sqlite:///", "")).parent / "render.db"
    env = {**os.environ, "RENDER": "true", "DATABASE_URL": f"sqlite:///{tmp}", "DISABLE_WORKER": "1"}
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert "secure" in out.stdout and "httponly" in out.stdout, out.stderr[-500:]


def test_no_plaintext_passwords_logged(client, caplog):
    caplog.set_level("DEBUG")
    login(client)
    client.post("/login", data={"email": "kit@nestmed.demo", "password": "wrong-one"})
    assert "pw-mo" not in caplog.text and "wrong-one" not in caplog.text


# ================================================================ lists and dashboards (R-LIST-01/02, R-DASH-01/03, R-CODER-01, R-STATE-06)
def _row_names(html):
    body = html.split("<tbody>")[-1].split("</tbody>")[0]
    return re.findall(r'<td class="font-medium">([^<]+)<div', body)


def test_sorting_orders_rows(client):
    login(client)
    asc = _row_names(client.get("/agency?tab=all&sort=patient&dir=asc").text)
    desc = _row_names(client.get("/agency?tab=all&sort=patient&dir=desc").text)
    assert asc == sorted(asc, key=str.lower) and desc == list(reversed(asc)) and len(asc) == 22


def test_branch_filter_rows_all_from_that_branch(client):
    login(client)
    html = client.get("/agency?tab=all&branch=Huntsville").text
    rows = html.split("<tbody>")[-1].split("</tbody>")[0].split("</tr>")[:-1]
    assert rows and all("<td>Huntsville</td>" in r for r in rows)


def test_mrn_search_on_queues(client):
    login(client)
    role(client, "CODER")
    assert _row_names(client.get("/coder?q=MRN-10587").text) == ["Ruth Calloway"]
    assert _row_names(client.get("/coder?tab=all&q=mrn-10612").text) == ["Walter Hensley"]
    role(client, "QA")
    assert _row_names(client.get("/qa?tab=all&q=MRN-10421").text) == ["Harold Brennan"]


def test_agency_tab_defaults_and_action_order(client, drain):
    login(client)
    html = client.get("/agency").text
    action = html.split("Action needed", 1)[1]
    assert action.index("Walter Hensley") < action.index("Evelyn Marsh")        # holds first
    v4, ver = vis("v4")
    client.post(f"/visits/{v4}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 30, "nurse_name": "N"})
    v3, ver = vis("v3")
    client.post(f"/visits/{v3}/hold/resolve", data={"version": ver, "response_text": "Electronically signed by Marcus Feld, MD on 11/30/2026"})
    drain()
    assert st(v3)[0] == Status.CODER_REVIEW and st(v4)[0] == Status.CODER_REVIEW
    assert "Showing 1–22 of 22" in client.get("/agency").text                   # nothing to do → opens on All visits


def test_manager_agency_filter_totals(client):
    login(client)
    role(client, "MANAGER")
    with db.session_scope() as s:
        aid = mo().agency_id
    html = client.get(f"/manager?agency={aid}").text
    assert "Showing 1–22 of 22" in html and "of 22 charts" in html


def test_coder_role_cannot_see_per_coder_scores(client):
    login(client)
    role(client, "CODER")
    assert "Tom Alvarez" not in client.get("/dashboard").text


def test_queue_badges_and_visit_type(client, drain):
    login(client)
    role(client, "CODER")
    rows = client.get("/coder").text.split("<tbody>")[-1]
    assert "SOC ·" in rows and ">New<" in rows
    v1, ver = vis("v1")
    with db.session_scope() as s:
        v = s.get(Visit, v1)
        v.check_manually = v.code_manually = True
    row = client.get("/coder").text.split("Harold Brennan", 1)[1].split("</tr>", 1)[0]
    assert "SOC ·" in row and "Check F2F" in row and "Code manually" in row


# ================================================================ AI failure screens (R-STEP2-06, R-STEP3-11, R-STEP3-03, R-AI-07)
def _fail_ai(client, drain, monkeypatch, step):
    from app.ai import standin
    def boom(*a, **k):
        raise RuntimeError("AI down")
    monkeypatch.setattr(standin.StandInProvider, "extract_f2f" if step == 2 else "suggest_codes", boom)
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 30, "nurse_name": "N"})
    drain()
    role(client, "CODER")
    return vid


def test_step3_only_failure_code_manually_screen(client, drain, monkeypatch):
    vid = _fail_ai(client, drain, monkeypatch, 3)
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        ctx = chart_context(s, v, "CODER")
        assert v.code_manually and not v.check_manually and ctx["working"] == []
    page = client.get(f"/visits/{vid}").text
    assert "AI coding failed after a retry" in page and "/documents/" in page and "Step 2 · F2F validation" in page


def test_step2_failure_check_manually_screen(client, drain, monkeypatch):
    vid = _fail_ai(client, drain, monkeypatch, 2)
    page = client.get(f"/visits/{vid}").text
    assert "Check F2F manually" in page and "/documents/" in page and st(vid)[0] == Status.CODER_REVIEW


def test_nurse_only_box_shows_nurse_words(client):
    login(client)
    role(client, "CODER")
    v2, _ = vis("v2")
    with db.session_scope() as s:
        quote = chart_context(s, s.get(Visit, v2), "CODER")["nurse_only"][0].quote
    assert quote and f"Nurse: “{quote}”" in client.get(f"/visits/{v2}").text


def test_ai_errors_logged_with_duration_and_without_key(client, drain, monkeypatch, caplog):
    import anthropic
    import httpx2
    from app.ai import base
    from app.ai.claude import ClaudeProvider
    key = "sk-" + "ant-" + "k" * 30
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", key)
    p = ClaudeProvider()
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    p.client.beta.messages.create = lambda **kw: (_ for _ in ()).throw(
        anthropic.AuthenticationError("invalid x-api-key", response=httpx2.Response(401, request=req), body=None))
    monkeypatch.setattr(base, "get_provider", lambda: p)
    import app.ai.jobs as jobs
    monkeypatch.setattr(jobs, "get_provider", lambda: p)
    caplog.set_level("DEBUG")
    login(client)
    v4, ver = vis("v4")
    client.post(f"/visits/{v4}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 30, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        runs = s.scalars(select(AIRun).where(AIRun.visit_id == v4)).all()
    assert runs and all(r.status == "error" and r.model == "claude-opus-5-5" and r.attempt == 2 for r in runs)
    assert all("401" in r.error for r in runs)
    blob = caplog.text + json.dumps([r.error for r in runs])
    assert key not in blob


def test_successful_ai_runs_record_duration_and_model(client, drain):
    login(client)
    v4, ver = vis("v4")
    client.post(f"/visits/{v4}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 30, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        runs = s.scalars(select(AIRun).where(AIRun.visit_id == v4)).all()
    assert {r.step for r in runs} == {2, 3} and all(r.duration_ms >= 0 and r.model == "stand-in" and r.output for r in runs)


# ================================================================ history, reset, seed (R-HIST-02, R-RESET-01/03, R-ROLE-05, R-SEED-05, R-UI-08)
def test_full_flow_records_every_event_type(client, drain):
    login(client)
    vid, ver = vis("v2")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": cj("L89.153")})
    client.post(f"/visits/{vid}/hold", data={"version": st(vid)[1], "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    role(client, "AGENCY")
    client.post(f"/visits/{vid}/hold/resolve", data={"version": st(vid)[1], "note": "done"})
    drain()
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": st(vid)[1], "action": "approve", "codes_json": cj("L89.153")})
    client.post("/settings/emr-failure")
    role(client, "QA")
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "codes_json": cj("L89.153")})
    drain()
    client.post("/settings/emr-failure")
    client.post(f"/visits/{vid}/emr/retry", data={"version": st(vid)[1]})
    drain()
    types = [e.type for e in events(vid)]
    for t in ["visit_created", "document_uploaded", "nurse_submitted", "step2", "step3", "to_coder", "codes_saved",
              "hold_sent", "hold_resolved", "approved", "qa_scored", "qa_done", "emr_failed", "emr_retry", "emr_written",
              "ready_to_bill"]:
        assert t in types, t
    assert [e.summary for e in events(vid) if e.type == "to_coder"][-1] == "Ready for coder review (re-code)."
    assert [e.clock for e in events(vid) if e.clock] == ["start", "pause", "resume", "stop"]


def test_reset_from_coder_and_qa_roles_and_cancels_emr_jobs(client):
    login(client)
    v1, ver = vis("v1")
    with db.session_scope() as s:
        s.add(Job(agency_id=mo().agency_id, visit_id=v1, kind="emr_write"))
        s.add(Job(agency_id=mo().agency_id, visit_id=v1, kind="ai_process"))
    for r in ("CODER", "QA"):
        role(client, r)
        assert client.post("/reset").status_code == 303
    with db.session_scope() as s:
        assert s.scalar(select(func.count(Job.id)).where(Job.agency_id == mo().agency_id)) == 0
        assert s.scalar(select(Event).where(Event.agency_id == mo().agency_id, Event.type == "reset")).actor == "Mo (QA)"


def test_seeded_history_is_varied_and_trend_reconciles(client):
    from app.views import metrics, weekly_qa
    with db.session_scope() as s:
        aid = mo().agency_id
        hist = s.scalars(select(Visit).where(Visit.agency_id == aid, Visit.seed_key == "hist")).all()
        weeks = {v.received_at.isocalendar()[1] for v in hist}
        assert len(weeks) >= 3 and all(utcnow() - v.received_at < timedelta(weeks=6) for v in hist)
        assert len({v.branch_id for v in hist}) >= 2
        assert s.scalar(select(func.count(Hold.id)).where(Hold.visit_id.in_([v.id for v in hist]))) >= 1
        scores = {r.score for r in s.scalars(select(QAReview).where(QAReview.agency_id == aid)).all()}
        assert len(scores) >= 2
        m, t = metrics(s, [aid]), weekly_qa(s, [aid])
        assert sum(x[1] for x in t["overall"] if x) == m["qa_count"]


# ================================================================ UI (R-UI-03/05/06, R-PLAT-08, R-PLAT-01)
def test_dropdown_chevron_has_icon_and_padding():
    css = (ROOT / "app" / "static" / "app.css").read_text()
    rule = css.split("select.input, header select{", 1)[1].split("}", 1)[0]
    assert "appearance:none" in rule and "padding-right" in rule and "background-image" in rule


def test_stepper_tooltips_agency_wording_and_not_on_lists(client):
    login(client)
    v3, _ = vis("v3")
    page = client.get(f"/visits/{v3}").text
    assert "waiting on you" in page and 'title="Hold for missing docs' in page
    role(client, "CODER")
    assert "waiting on agency" in client.get(f"/visits/{v3}").text
    for path in ["/agency?tab=all", "/coder", "/dashboard"]:
        assert "1. Visit" not in client.get(path).text


def test_unbalanced_breakdown_shows_warning(client, monkeypatch):
    login(client)
    v1, _ = vis("v1")
    real = tat.breakdown
    def broken(evs, now):
        b = real(evs, now)
        b.hold_s += 3600
        return b
    monkeypatch.setattr(tat, "breakdown", broken)
    assert "Breakdown does not add up" in client.get(f"/visits/{v1}").text


def test_banner_on_every_page_including_login(client):
    assert "Demo — fictional data only" in client.get("/login").text
    login(client)
    v1, _ = vis("v1")
    for path in ["/agency", f"/visits/{v1}", "/dashboard", "/agency/visits/new"]:
        assert "Demo — fictional data only" in client.get(path).text, path


def test_platform_is_fastapi_with_jinja_templates():
    from fastapi import FastAPI
    from jinja2 import Environment
    from app.main import app
    from app.templating import templates
    assert isinstance(app, FastAPI) and isinstance(templates.env, Environment)
    assert "react" not in (ROOT / "requirements.txt").read_text().lower()



def test_code_check_rejects_bad_body_cleanly(client):
    login(client)
    vid, _ = vis("v1")
    assert client.post(f"/visits/{vid}/codes/check", content=b"not json", headers={"content-type": "application/json"}).status_code == 400
    assert client.post(f"/visits/{vid}/codes/check", json=["I10"]).status_code == 400



# ================================================================ second review: critical fixes
def test_codes_without_physician_evidence_are_never_coded(client):
    """R-STEP3-02 / R-STEP3-03 enforced by the app, not just the prompt."""
    from app.pipeline import apply_results
    from app.workflow import transition
    login(client)
    vid, _ = vis("v4")
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        transition(s, v, Status.PROCESSING)
        soc = v.soc_date.isoformat()
        f2f = {"readable": True, "signed": True, "signature_date": soc, "f2f_date": soc, "primary_diagnosis": "HF",
               "secondary_diagnoses": [{"text": "HTN", "quote": ""}], "home_care_recommended": True}
        apply_results(s, v, {"provider": "t", "model": "", "has_physician_doc": True, "step2": f2f, "step2_error": "",
                             "step3_error": "", "doc_titles": ["Physician note"], "step3": {"nurse_only_conditions": [], "codes": [
                                 {"code": "I50.9", "evidence": [{"source": "physician", "document": 1, "quote": "HF"}]},
                                 {"code": "J44.9", "evidence": [{"source": "nurse", "document": None, "quote": "uses albuterol"}]},
                                 {"code": "I10", "evidence": []}]}})
    with db.session_scope() as s:
        ctx = chart_context(s, s.get(Visit, vid), "CODER")
        assert [c["code"] for c in ctx["working"]] == ["I50.9"]
        nurse_only = {f.code: f.quote for f in ctx["nurse_only"]}
        assert nurse_only == {"J44.9": "uses albuterol", "I10": ""}


def test_production_never_uses_the_default_session_secret():
    code = "from app import config; print(config.IS_PROD, config.SESSION_SECRET == 'dev-only-secret-change-me', len(config.SESSION_SECRET))"
    env = {k: v for k, v in os.environ.items() if k != "SESSION_SECRET"}
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**env, "RENDER": "true"}, capture_output=True, text=True)
    is_prod, is_default, length = out.stdout.split()
    assert is_prod == "True" and is_default == "False" and int(length) >= 40
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**env, "RENDER": "true", "SESSION_SECRET": "s3cret"},
                         capture_output=True, text=True)
    assert out.stdout.split()[1] == "False" and out.stdout.split()[2] == "6"


def test_reset_leaves_other_sandboxes_exactly_as_they_were(client):
    with db.session_scope() as s:
        kit = s.scalar(select(User).where(User.key == "kit"))
        kit_v1 = s.scalar(select(Visit).where(Visit.agency_id == kit.agency_id, Visit.seed_key == "v1")).id
    login(client, "kit")
    role(client, "CODER")
    client.post(f"/visits/{kit_v1}/codes", data={"version": st(kit_v1)[1], "action": "approve", "codes_json": cj("E11.42")})
    assert st(kit_v1)[0] == Status.QA_REVIEW
    kit_events = [(e.id, e.type) for e in events(kit_v1)]
    login(client, "mo")
    assert client.post("/reset").status_code == 303
    assert st(kit_v1)[0] == Status.QA_REVIEW and [(e.id, e.type) for e in events(kit_v1)] == kit_events



def test_dashboard_scoped_to_own_agency(client):
    login(client)
    for r in ("AGENCY", "CODER", "QA"):
        role(client, r)
        assert "of 22 charts" in client.get("/dashboard").text, r


def test_hold_sources_recorded(client, drain):
    login(client)
    v1, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{v1}/hold", data={"version": ver, "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    v3, _ = vis("v3")
    with db.session_scope() as s:
        assert s.scalar(select(Hold).where(Hold.visit_id == v1)).source == "CODER"
        assert s.scalar(select(Hold).where(Hold.visit_id == v3)).source == "AI"


def test_no_claim_feature(client):
    from app.routes.web import router
    assert not [r.path for r in router.routes if "claim" in r.path.lower()]
    login(client)
    role(client, "CODER")
    v1, _ = vis("v1")
    assert "Claim" not in client.get("/coder").text and "Claim" not in client.get(f"/visits/{v1}").text


def test_session_secret_fallbacks_in_process(monkeypatch):
    import importlib
    import dotenv
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)   # don't pick up the local .env during reload
    try:
        monkeypatch.setenv("RENDER", "true")
        importlib.reload(config)
        assert config.IS_PROD and config.SESSION_SECRET != "dev-only-secret-change-me" and len(config.SESSION_SECRET) >= 40
        monkeypatch.delenv("RENDER")
        importlib.reload(config)
        assert not config.IS_PROD and config.SESSION_SECRET == "dev-only-secret-change-me"
        monkeypatch.setenv("SESSION_SECRET", "explicit-secret")            # an explicitly set secret is always used
        importlib.reload(config)
        assert config.SESSION_SECRET == "explicit-secret"
    finally:
        monkeypatch.undo()
        importlib.reload(config)


# ================================================================ second review: weak tests made strict
@pytest.mark.parametrize("bad_f2f", [{"readable": True}, {"readable": "yes", "signed": True, "home_care_recommended": True,
                                                          "secondary_diagnoses": []}, ["not", "an", "object"]])
def test_malformed_ai_f2f_output_is_a_failure_not_a_hold(client, drain, monkeypatch, bad_f2f):
    """R-AI-02: wrong-shaped output is retried then flagged for manual check — never treated as 'unreadable'."""
    from app.ai import standin
    calls = []
    monkeypatch.setattr(standin.StandInProvider, "extract_f2f", lambda *a, **k: calls.append(1) or bad_f2f)
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 30, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert v.status == Status.CODER_REVIEW and v.check_manually and len(calls) == 2
        assert s.scalar(select(Hold).where(Hold.visit_id == vid)) is None


def test_malformed_ai_codes_output_is_a_failure(client, drain, monkeypatch):
    from app.ai import standin
    monkeypatch.setattr(standin.StandInProvider, "suggest_codes", lambda *a, **k: {"codes": [{"code": 123}]})
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 30, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert v.code_manually and chart_context(s, v, "CODER")["working"] == []


def test_due_soon_and_overdue_shown_on_list_rows(client):
    login(client)
    role(client, "CODER")
    row = lambda html, name: html.split(name, 1)[1].split("</tr>", 1)[0]   # noqa: E731
    assert "Due soon" in row(client.get("/coder").text, "Ruth Calloway")
    v1, _ = vis("v1")
    with db.session_scope() as s:                            # move Harold's clock start back 60 business hours
        from app.seed.seed import business_ago
        e = s.scalar(select(Event).where(Event.visit_id == v1, Event.clock == "start"))
        e.at = business_ago(utcnow(), 60)
    assert re.search(r"\d+h overdue", row(client.get("/coder").text, "Harold Brennan"))


def test_agency_sees_no_codes_before_ready_to_bill(client):
    login(client)
    v1, _ = vis("v1")
    with db.session_scope() as s:
        codes = [c["code"] for c in chart_context(s, s.get(Visit, v1), "CODER")["coder_codes"]]
    page = client.get(f"/visits/{v1}").text
    assert codes and not any(c in page for c in codes)


def test_coded_by_and_qa_by_are_the_acting_users_and_ignore_form_input(client):
    from app.seed.seed import hash_pw
    with db.session_scope() as s:
        s.add(User(agency_id=mo().agency_id, key="zed", name="Zed", email="zed@nestmed.demo", password_hash=hash_pw("pw-zed")))
    login(client, "mo")
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42"),
                                              "coded_by": "Hacker", "qa_by": "Hacker"})
    assert client.post("/login", data={"email": "zed@nestmed.demo", "password": "pw-zed"}).status_code == 303
    role(client, "QA")
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "codes_json": cj("E11.42"),
                                           "qa_by": "Hacker"})
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert (v.coded_by, v.qa_by) == ("Mo", "Zed")


def test_schema_rebuild_discards_changed_data(client):
    from app.models import Meta
    from app.seed.seed import ensure_schema, ensure_users
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42")})
    role(client, "AGENCY")
    new_visit(client, name="Extra Visit")
    with db.session_scope() as s:
        s.get(Meta, "schema_version").value = "0"
    ensure_schema()
    ensure_users()
    with db.session_scope() as s:
        assert s.scalar(select(func.count(Visit.id))) == 110
        assert not s.scalar(select(Patient).where(Patient.name == "Extra Visit"))
        v1 = s.scalar(select(Visit).where(Visit.agency_id == mo().agency_id, Visit.seed_key == "v1"))
        assert v1.status == Status.CODER_REVIEW


def test_laterality_negative_cases():
    from app.rules.codes import evaluate
    lat = lambda codes, notes: [f for f in evaluate(codes, notes) if f.kind == "laterality"]   # noqa: E731
    assert lat(["I50.9", "M17.10"], "knee pain, no side mentioned") == []
    assert lat(["I50.9", "M17.11"], "right knee pain") == []
    assert lat(["I50.9", "M17.10"], "right knee pain")[0].fixes == [{"action": "replace", "code": "M17.10", "with": "M17.11"}]


def test_history_rows_only_deleted_by_reset():
    """R-HIST-03: no code path updates or deletes history rows except a sandbox reset."""
    hits = []
    for f in (ROOT / "app").rglob("*.py"):
        src = f.read_text()
        if re.search(r"delete\(Event\)|update\(Event\)|Event\.__table__\.(update|delete)", src):
            hits.append(f.relative_to(ROOT).as_posix())
    assert hits == ["app/seed/seed.py"]
    seed_src = (ROOT / "app" / "seed" / "seed.py").read_text()
    fn = seed_src.split("def reset_agency", 1)[1]
    assert "delete(Event).where(Event.agency_id == agency_id)" in fn


def test_no_pdgm_check_at_step2():
    from datetime import date
    from app.rules.step2 import run_checks
    ex = {"readable": True, "signed": True, "signature_date": "2026-11-18", "f2f_date": "2026-11-18",
          "primary_diagnosis": "Gait abnormality", "secondary_diagnoses": [{"text": "x", "quote": ""}],
          "home_care_recommended": True}
    assert all(c.outcome == "pass" for c in run_checks(ex, True, date(2026, 11, 20), "SOC"))


def test_code_search_billable_only_and_any_word_order():
    from app.codes_ref import search
    assert "I50" not in [i.dotted for i in search("I50", limit=200)] and search("I50")
    assert {i.dotted for i in search("failure heart", limit=200)} == {i.dotted for i in search("heart failure", limit=200)}


def test_excludes1_reference_data_size_and_known_rule():
    data = json.loads((ROOT / "app" / "data" / "excludes1.json").read_text())
    assert len(data) == 6792
    assert ["E11", ["E10"], "type 1 diabetes mellitus (E10.-)"] in data


def test_route_list_has_no_signup_reset_or_sso():
    from app.routes.web import router
    paths = " ".join(r.path for r in router.routes).lower()
    assert not re.search(r"signup|register|password|forgot|oauth|sso|google", paths)


def test_hold_age_and_alert_on_agency_action_list(client):
    login(client)
    row = client.get("/agency?tab=action").text.split("Walter Hensley", 1)[1].split("</a>", 1)[0]
    assert re.search(r"open \d+ business h", row) and "over 2 business days" in row


GOOD_F2F = {"readable": True, "signed": True, "home_care_recommended": True, "secondary_diagnoses": [], "primary_diagnosis": None}


@pytest.mark.parametrize("bad", [
    None, {**GOOD_F2F, "signed": "yes"}, {**GOOD_F2F, "secondary_diagnoses": "HTN"}, {**GOOD_F2F, "primary_diagnosis": 5},
])
def test_f2f_shape_check_rejects_each_bad_field(bad):
    from app.ai.base import AIError
    from app.pipeline import check_f2f_shape
    with pytest.raises(AIError):
        check_f2f_shape(bad)


@pytest.mark.parametrize("bad", [
    None, {"codes": "I10"}, {"codes": [{"code": "I10"}]}, {"codes": [{"code": "I10", "evidence": []}], "nurse_only_conditions": "COPD"},
])
def test_codes_shape_check_rejects_each_bad_field(bad):
    from app.ai.base import AIError
    from app.pipeline import check_codes_shape
    with pytest.raises(AIError):
        check_codes_shape(bad)


def test_shape_checks_accept_valid_output():
    from app.pipeline import check_codes_shape, check_f2f_shape
    check_f2f_shape({**GOOD_F2F, "primary_diagnosis": "HF"})
    check_codes_shape({"codes": [{"code": "I10", "evidence": []}]})                      # nurse_only list optional
    check_codes_shape({"codes": [], "nurse_only_conditions": [{"condition": "COPD", "quote": ""}]})
