"""Branch-coverage tests: every remaining if/else path in the app, grouped by module."""
import base64
import importlib
import json
import time
from datetime import date, datetime, timedelta
from types import SimpleNamespace as NS

import pytest
from itsdangerous import TimestampSigner
from sqlalchemy import select

from app import config, db, tat
from app.ai import jobs
from app.ai.base import DocInput
from app.ai.standin import StandInProvider, _iso, _text
from app.models import (Agency, CodeSet, Document, Hold, Job, Meta, Patient, Status, User, Visit, utcnow)
from app.views import chart_context, events_for, filter_sort_page, local, stepper, weekly_qa
from tests.conftest import login, role
from tests.test_gaps import branch, cj, mo, new_visit, st, vis


def ev(at, clock):
    return NS(at=at, clock=clock, id=0)


T0 = datetime(2026, 11, 23, 15, 0)   # Monday 09:00 CT


# ---------------------------------------------------------------- tat.py
def test_business_seconds_reversed_range_is_zero():
    assert tat.business_seconds(T0, T0) == 0 and tat.business_seconds(T0 + timedelta(hours=1), T0) == 0


def test_clock_labels_every_state():
    assert tat.compute([], T0).label == "Not started" and tat.compute([], T0).remaining_label == ""
    c = tat.compute([ev(T0, "start")], T0 + timedelta(minutes=30))
    assert c.label == "30m of 48h" and c.remaining_label == "47h left"
    c = tat.compute([ev(T0, "start")], T0 + timedelta(hours=47, minutes=40))
    assert c.remaining_label == "20m left"
    c = tat.compute([ev(T0, "start")], T0 + timedelta(hours=60))
    assert c.remaining_label == "12h overdue"
    c = tat.compute([ev(T0, "start"), ev(T0 + timedelta(hours=2), "pause")], T0 + timedelta(hours=5))
    assert c.label == "Paused · 2h of 48h"
    c = tat.compute([ev(T0, "start"), ev(T0 + timedelta(hours=3), "stop")], T0 + timedelta(hours=9))
    assert c.label == "Done · 3h of 48h" and c.remaining_label == ""


def test_clock_stop_while_paused_and_ignores_out_of_order_events():
    evs = [ev(T0, "start"), ev(T0 + timedelta(hours=1), "resume"),            # resume while running: ignored
           ev(T0 + timedelta(hours=2), "pause"), ev(T0 + timedelta(hours=3), "pause"),  # double pause: ignored
           ev(T0 + timedelta(hours=4), "stop"), ev(T0 + timedelta(hours=5), "start")]   # restart after stop: ignored
    c = tat.compute(evs, T0 + timedelta(hours=9))
    assert c.state == "stopped" and round(c.elapsed_hours) == 2
    bd = tat.breakdown(evs, T0 + timedelta(hours=9))
    assert bd.balanced and round(bd.hold_s / 3600) == 2 and bd.holds[-1][1] == T0 + timedelta(hours=4)


def test_breakdown_not_started():
    bd = tat.breakdown([], T0)
    assert bd.received is None and bd.calendar_s == 0 and bd.balanced


# ---------------------------------------------------------------- views.py
def test_local_and_events_for_empty(client):
    assert local(None) == ""
    with db.session_scope() as s:
        assert events_for(s, []) == {}


def test_list_filters_type_agency_and_due(client):
    login(client)
    with db.session_scope() as s:
        vs = s.scalars(select(Visit)).all()
        from app.views import clocks_for
        cl = clocks_for(s, vs)
        base = {"q": "", "status": "", "type": "", "branch": "", "due": "", "agency": "", "sort": "", "dir": "asc",
                "page": 1, "tab": ""}
        assert all(v.visit_type == "ROC" for v in filter_sort_page(vs, cl, {**base, "type": "ROC"})["rows"])
        aid = str(mo().agency_id)
        assert filter_sort_page(vs, cl, {**base, "agency": aid})["total"] == 22
        due = filter_sort_page(vs, cl, {**base, "due": "due_soon"})["rows"]
        assert due and all(cl[v.id].due_soon for v in due)
        over = filter_sort_page(vs, cl, {**base, "due": "overdue"})["rows"]
        assert all(cl[v.id].overdue and cl[v.id].state != "stopped" for v in over)
        assert filter_sort_page(vs, cl, {**base, "page": 99})["page"] == filter_sort_page(vs, cl, base)["pages"]
    assert client.get("/agency?tab=all&page=abc").status_code == 200       # bad page number → page 1


def test_weekly_trend_ignores_reviews_outside_window(client):
    with db.session_scope() as s:
        t = weekly_qa(s, [mo().agency_id], weeks=1, now=datetime(2027, 6, 1))
        assert t["overall"] == [None]


def test_stepper_processing_and_qa_states(client):
    v = NS(status=Status.PROCESSING, recode=False)
    assert {x["n"]: x["state"] for x in stepper(v, [], [])}[2] == "current"
    assert {x["n"]: x["state"] for x in stepper(v, [], [NS(source="AI")])}[6] == "current"
    v = NS(status=Status.QA_REVIEW, recode=False)
    s = {x["n"]: x["state"] for x in stepper(v, [], [])}
    assert s[8] == "current" and s[5] == "skipped"            # QA can't place holds, so 5-7 are not needed
    v = NS(status=Status.READY_TO_BILL, recode=False)
    assert {x["n"]: x["state"] for x in stepper(v, [], [])}[6] == "skipped"


# ---------------------------------------------------------------- auth.py / main.py
def _session_cookie(data: dict) -> str:
    payload = base64.b64encode(json.dumps(data).encode())
    return TimestampSigner(config.SESSION_SECRET).sign(payload).decode()


def test_bad_password_hash_and_deleted_user_and_bad_role(client):
    with db.session_scope() as s:
        s.scalar(select(User).where(User.key == "osama")).password_hash = "not-a-bcrypt-hash"
    assert client.post("/login", data={"email": "osama@nestmed.demo", "password": "pw-osama"}).status_code == 401
    client.cookies.set("nm_session", _session_cookie({"user_id": 999999}))
    assert client.get("/agency").headers["location"] == "/login"                 # unknown user → logged out
    client.cookies.set("nm_session", _session_cookie({"user_id": mo().id, "role": "ADMIN"}))
    assert client.get("/").headers["location"] == "/agency"                      # invalid role → Agency


def test_manager_cannot_write_own_agency_chart(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "MANAGER")
    r = client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42")})
    assert st(vid)[0] == Status.CODER_REVIEW
    assert client.post("/settings/emr-failure").status_code == 403


def test_json_endpoints_return_401_when_logged_out(client):
    assert client.get("/api/codes?q=I50").status_code == 401
    assert client.get("/visits/1/status.json").status_code == 401
    assert client.get("/healthz").json() == {"ok": True}


def test_home_redirects_by_role_and_invalid_role_ignored(client):
    login(client)
    for r, home in [("CODER", "/coder"), ("QA", "/qa"), ("MANAGER", "/manager"), ("AGENCY", "/agency")]:
        role(client, r)
        assert client.get("/").headers["location"] == home
    assert client.post("/role", data={"role": "ADMIN"}).headers["location"] == "/"
    assert client.get("/").headers["location"] == "/agency"


def test_lifespan_starts_and_recovers_worker(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    started = []
    monkeypatch.delenv("DISABLE_WORKER", raising=False)
    monkeypatch.setattr(jobs, "start_worker", lambda: started.append("start"))
    monkeypatch.setattr(jobs, "recover", lambda: started.append("recover"))
    with TestClient(app):
        pass
    assert started == ["recover", "start"]


def test_config_uses_remote_db_on_render(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@neon/db")
    try:
        importlib.reload(config)
        assert config.DATABASE_URL == "postgresql://u:p@neon/db" and config.IS_PROD
    finally:
        monkeypatch.delenv("RENDER")
        importlib.reload(config)
    assert config.DATABASE_URL.startswith("sqlite") and not config.IS_PROD


def test_db_url_variants(monkeypatch):
    from app import db as dbmod
    seen = []
    monkeypatch.setattr(dbmod, "create_engine", lambda url, **kw: seen.append(url) or "e")
    dbmod.make_engine("postgresql://u:p@h/db")
    dbmod.make_engine("postgresql+psycopg://u:p@h/db")
    assert seen == ["postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"]


# ---------------------------------------------------------------- jobs.py
def test_run_job_edge_cases(client):
    login(client)
    jobs.run_job(999999)                                       # unknown job: no error
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40, "nurse_name": "N"})
    with db.session_scope() as s:
        job = s.scalar(select(Job).where(Job.visit_id == vid))
        jid = job.id
        s.get(Visit, vid).status = Status.CODER_REVIEW         # chart no longer processing
    jobs.run_job(jid)
    with db.session_scope() as s:
        assert s.get(Job, jid).status == "done"
        v1 = s.scalar(select(Visit).where(Visit.agency_id == mo().agency_id, Visit.seed_key == "v1"))
        emr = Job(agency_id=v1.agency_id, visit_id=v1.id, kind="emr_write")
        s.add(emr)
        s.flush()
        eid = emr.id
    jobs.run_job(eid)                                          # emr job but chart not WRITING_TO_EMR: nothing written
    with db.session_scope() as s:
        assert s.get(Job, eid).status == "done" and s.get(Visit, v1.id).status == Status.CODER_REVIEW


def test_run_job_visit_deleted(client):
    login(client)
    vid = new_visit(client, name="Gone")
    with db.session_scope() as s:
        j = Job(agency_id=mo().agency_id, visit_id=vid, kind="ai_process")
        s.add(j)
        s.flush()
        jid = j.id
    with db.session_scope() as s:
        s.execute(Visit.__table__.update().where(Visit.id == vid).values(status=Status.PROCESSING))
    with db.engine.begin() as conn:                               # remove the visit but keep the job row
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.exec_driver_sql(f"DELETE FROM visit WHERE id={vid}")
    jobs.run_job(jid)
    with db.session_scope() as s:
        assert s.get(Job, jid).status == "done"


def test_worker_loop_processes_jobs_and_survives_errors(client, monkeypatch):
    login(client)
    vid, ver = vis("v4")
    calls = {"n": 0}
    real_claim = jobs._claim

    def flaky_claim():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db hiccup")                   # loop must survive this
        return real_claim()

    monkeypatch.setattr(jobs, "_claim", flaky_claim)
    t = jobs.start_worker()
    assert jobs.start_worker() is None                        # idempotent
    try:
        client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40, "nurse_name": "N"})
        deadline = time.time() + 20
        while time.time() < deadline and st(vid)[0] == Status.PROCESSING:
            time.sleep(0.2)
        assert st(vid)[0] == Status.CODER_REVIEW and calls["n"] >= 2
    finally:
        jobs.stop_worker(t)


# ---------------------------------------------------------------- stand-in AI
def test_standin_helpers_and_unreadable():
    assert _iso(None) is None and _iso("31/31/2026") is None and _iso("2026-11-20") == "2026-11-20"
    assert _text(DocInput(kind="physician", title="x", mime="application/pdf", data=b"junk")) == ""
    out = StandInProvider().extract_f2f([DocInput(kind="physician", title="x", mime="text/plain", text="   ")], "2026-11-20", "SOC")
    assert out["readable"] is False


def test_standin_coding_edge_cases():
    p = StandInProvider()
    out = p.suggest_codes([], "", {"primary_diagnosis": None,
                                   "secondary_diagnoses": [{"text": "Heart failure"}, {"text": "heart failure again"},
                                                           {"text": "Something unknown"}]})
    assert [c["code"] for c in out["codes"]] == ["I50.9"]


# ---------------------------------------------------------------- pipeline.py
def test_ai_codes_capped_at_25_and_bad_nurse_only_entries_skipped(client):
    from app.codes_ref import search
    from app.pipeline import apply_results
    from app.workflow import transition
    login(client)
    vid, _ = vis("v4")
    many = [i.dotted for i in search("diabetes", limit=30)]
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        transition(s, v, Status.PROCESSING)
        f2f = {"readable": True, "signed": True, "signature_date": v.soc_date.isoformat(), "f2f_date": v.soc_date.isoformat(),
               "primary_diagnosis": "x", "secondary_diagnoses": [{"text": "y", "quote": ""}], "home_care_recommended": True}
        apply_results(s, v, {"provider": "t", "model": "", "has_physician_doc": True, "step2": f2f, "step2_error": "",
                             "step3": {"codes": [{"code": c, "evidence": [{"source": "physician", "document": 1, "quote": "dx"}]}
                                                 for c in many],
                                       "nurse_only_conditions": ["not a dict", {"quote": "no condition"}, {"condition": "COPD"}]},
                             "step3_error": ""})
    with db.session_scope() as s:
        ctx = chart_context(s, s.get(Visit, vid), "CODER")
        assert len(ctx["ai_codes"]) == config.MAX_CODES and [f.text for f in ctx["nurse_only"]] == ["COPD"]


def test_final_code_set_fallbacks(client):
    from app.pipeline import final_code_set
    login(client)
    v1, _ = vis("v1")
    v4, _ = vis("v4")
    with db.session_scope() as s:
        assert final_code_set(s, s.get(Visit, v1)).source == "CODER"       # no QA set yet
        assert final_code_set(s, s.get(Visit, v4)) is None                 # nothing coded


# ---------------------------------------------------------------- rules
def test_more_code_rule_paths():
    from app.rules.codes import evaluate
    k = lambda codes, notes="": {f.kind: f for f in evaluate(codes, notes)}  # noqa: E731
    assert "combination" in k(["I11.0", "N18.30", "I50.9"])                 # I11.0 + CKD → I13.0
    assert "combination" in k(["E11.9", "N18.30"])                          # diabetes + CKD → E11.22
    f = k(["E11.22"])["combination"]
    assert "N18" in f.message                                               # E11.22 without the CKD stage
    lat = k(["M17.10"], "left knee pain").get("laterality")
    assert lat and lat.fixes and lat.fixes[0]["with"] == "M17.12"
    no_fix = k(["S82.90XA"], "right leg fracture")                          # unspecified side, no exact sibling text
    assert "laterality" not in no_fix or no_fix["laterality"].fixes == []


def test_step2_bad_dates_treated_as_missing():
    from app.rules.step2 import run_checks
    ex = {"readable": True, "signed": True, "signature_date": "not a date", "f2f_date": "2026-13-45",
          "primary_diagnosis": "HF", "secondary_diagnoses": [], "home_care_recommended": True}
    out = {c.code: c.outcome for c in run_checks(ex, True, date(2026, 11, 20), "SOC")}
    assert out["C5"] == "stop" and out["C6"] == "stop"


def test_search_code_prefix_without_results_falls_back_to_words():
    from app.codes_ref import search
    assert search("Z99.999") == []


# ---------------------------------------------------------------- seeding
def test_seed_without_saved_results_uses_standin_and_user_without_password(client, monkeypatch, tmp_path):
    from app.seed import seed
    monkeypatch.setattr(seed, "PRECOMPUTED", tmp_path / "missing.json")
    login(client)
    assert client.post("/reset").status_code == 303
    with db.session_scope() as s:
        v3 = s.scalar(select(Visit).where(Visit.agency_id == mo().agency_id, Visit.seed_key == "v3"))
        assert v3.status == Status.ON_HOLD
    monkeypatch.setattr(config, "all_users", lambda: config.USERS + [("zed", "Zed")])
    seed.ensure_users()
    with db.session_scope() as s:
        z = s.scalar(select(User).where(User.key == "zed"))
        assert z is not None
    assert client.post("/login", data={"email": "zed@nestmed.demo", "password": ""}).status_code == 401


def test_ensure_schema_creates_meta_row_when_missing(client):
    from app.seed.seed import ensure_schema
    with db.session_scope() as s:
        s.delete(s.get(Meta, "schema_version"))
    ensure_schema()
    with db.session_scope() as s:
        assert s.get(Meta, "schema_version") is not None


# ---------------------------------------------------------------- routes
def test_parse_codes_bad_input(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": "{not json"})
    assert st(vid)[1] == ver                                                 # rejected, nothing saved
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": json.dumps(
        ["not a dict", {"code": ""}, {"code": "e11.42", "symptom_rating": "x"}, {"code": "J44.9", "symptom_rating": 9},
         {"code": "I10", "symptom_rating": 2}])})
    with db.session_scope() as s:
        codes = chart_context(s, s.get(Visit, vid), "CODER")["coder_codes"]
        assert [(c["code"], c["symptom_rating"]) for c in codes] == [("E11.42", None), ("J44.9", None), ("I10", 2)]


def test_new_visit_form_validation(client):
    login(client)
    data = {"visit_type": "SOC", "soc_date": "2026-11-20", "branch_id": branch()}
    with db.session_scope() as s:
        kit = s.scalar(select(User).where(User.key == "kit"))
        other_patient = s.scalar(select(Patient).where(Patient.agency_id == kit.agency_id)).id
    for bad in [{"patient_id": str(other_patient)}, {"patient_id": "new", "patient_name": ""},
                {"patient_id": "new", "patient_name": "No Date", "soc_date": ""},
                {"patient_id": "new", "patient_name": "Bad Branch", "branch_id": "abc"},
                {"patient_id": "new", "patient_name": "Bad Type", "visit_type": "XYZ", "dob": "1950-01-02"}]:
        client.post("/agency/visits", data={**data, **bad})
    with db.session_scope() as s:
        names = {p.name for p in s.scalars(select(Patient).where(Patient.agency_id == mo().agency_id)).all()}
        assert "No Date" not in names and "Bad Branch" not in names
        bt = s.scalar(select(Visit).join(Visit.patient).where(Visit.patient.has(name="Bad Type")))
        assert bt.visit_type == "SOC"                                         # unknown type → SOC


def test_add_document_requires_content_and_empty_upload_ignored(client):
    login(client)
    vid, _ = vis("v4")
    client.post(f"/visits/{vid}/documents", data={}, files={"physician_file": ("empty.pdf", b"", "application/pdf")})
    with db.session_scope() as s:
        assert len(s.scalars(select(Document).where(Document.visit_id == vid)).all()) == 1


def test_nurse_visit_date_saved(client):
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "draft", "notes": "draft", "nurse_visit_date": "2026-11-21"})
    with db.session_scope() as s:
        assert s.get(Visit, vid).nurse_visit_date == date(2026, 11, 21)


def test_resolve_without_open_hold_and_upload_only(client, drain):
    login(client)
    v1, ver = vis("v1")
    client.post(f"/visits/{v1}/hold/resolve", data={"version": ver, "note": "x"})
    assert st(v1)[0] == Status.CODER_REVIEW
    from app.pdfutil import make_pdf
    v3, ver = vis("v3")
    client.post(f"/visits/{v3}/hold/resolve", data={"version": ver},
                files={"files": ("only.pdf", make_pdf("Physician note"), "application/pdf")})
    assert st(v3)[0] == Status.PROCESSING
    with db.session_scope() as s:
        docs = s.scalars(select(Document).where(Document.visit_id == v3, Document.kind == "hold_response")).all()
        assert [d.source for d in docs] == ["upload"]


def test_status_json_and_wrong_status_actions(client):
    login(client)
    v4, ver = vis("v4")
    assert client.get(f"/visits/{v4}/status.json").json() == {"status": Status.AWAITING_NURSE_NOTES, "version": ver}
    role(client, "CODER")
    client.post(f"/visits/{v4}/codes", data={"version": ver, "action": "save", "codes_json": cj("I10")})
    role(client, "QA")
    client.post(f"/visits/{v4}/qa", data={"version": ver, "action": "save", "codes_json": cj("I10")})
    assert st(v4) == (Status.AWAITING_NURSE_NOTES, ver)


def test_hold_bad_json_and_hold_saves_codes(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": "{bad"})
    assert st(vid)[0] == Status.CODER_REVIEW
    client.post(f"/visits/{vid}/hold", data={"version": ver, "codes_json": cj("E11.42", "Z79.4"),
                                             "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    with db.session_scope() as s:
        assert [c["code"] for c in chart_context(s, s.get(Visit, vid), "CODER")["coder_codes"]] == ["E11.42", "Z79.4"]
    assert st(vid)[0] == Status.ON_HOLD


def test_documents_endpoint(client):
    login(client)
    vid, _ = vis("v1")
    with db.session_scope() as s:
        docs = s.scalars(select(Document).where(Document.visit_id == vid)).all()
        pdf = next(d.id for d in docs if d.mime == "application/pdf")
        txt = next(d.id for d in docs if d.kind == "nurse_note")
    r = client.get(f"/documents/{pdf}")
    assert r.headers["content-type"] == "application/pdf" and "inline" in r.headers["content-disposition"]
    assert client.get(f"/documents/{txt}").headers["content-type"].startswith("text/plain")
    assert client.get("/documents/999999").status_code == 404
    login(client, "kit")
    assert client.get(f"/documents/{pdf}").status_code == 404                 # other tester's document


def test_queue_all_tab_and_unknown_export_format(client, drain):
    login(client)
    role(client, "CODER")
    assert "Showing 1–22 of 22" in client.get("/coder?tab=all").text
    from tests.test_requirements import _ready
    vid = _ready(client, drain)
    assert client.get(f"/visits/{vid}/export.xml").status_code == 404


# ---------------------------------------------------------------- last branches
def test_mark_job_when_row_gone_and_worker_helpers(client):
    with db.session_scope() as s:
        jobs._mark(s, 999999, "done")                           # no error when the job no longer exists
    assert jobs.drain(max_jobs=0) == 0
    jobs.stop_worker()                                          # safe without a thread handle


def test_manager_write_guard_inside_load_visit(client):
    from fastapi import HTTPException
    from app.auth import Ctx, load_visit
    login(client)
    vid, _ = vis("v1")
    with db.session_scope() as s:
        ctx = Ctx(user=s.get(User, mo().id), role="MANAGER")
        assert load_visit(s, ctx, vid).id == vid                # read OK
        with pytest.raises(HTTPException) as e:
            load_visit(s, ctx, vid, write=True)
        assert e.value.status_code == 403


def test_stepper_awaiting_and_emr_states():
    s = {x["n"]: x["state"] for x in stepper(NS(status=Status.AWAITING_NURSE_NOTES, recode=False), [], [])}
    assert s[1] == "current" and s[2] == "upcoming"
    s = {x["n"]: x["state"] for x in stepper(NS(status=Status.EMR_WRITE_FAILED, recode=False), [], [])}
    assert s[9] == "failed" and s[8] == "done"
    s = {x["n"]: x["state"] for x in stepper(NS(status=Status.WRITING_TO_EMR, recode=False), [], [])}
    assert s[9] == "current"


def test_hold_with_codes_on_chart_not_in_coder_review(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42")})
    client.post(f"/visits/{vid}/hold", data={"version": st(vid)[1], "codes_json": cj("I10"),
                                             "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    assert st(vid)[0] == Status.QA_REVIEW                       # coder can't hold a chart that's in QA


def test_laterality_warning_without_exact_replacement():
    from app.rules.codes import evaluate
    f = next(f for f in evaluate(["I69.351", "G81.00"], "weakness of the right side") if f.kind == "laterality")
    assert f.code == "G81.00" and f.fixes == []                 # right dominant / non-dominant: coder must choose


def test_unknown_job_kind_fails_loudly(client):
    login(client)
    vid, _ = vis("v1")
    with db.session_scope() as s:
        j = Job(agency_id=mo().agency_id, visit_id=vid, kind="mystery")
        s.add(j)
        s.flush()
        jid = j.id
    jobs.run_job(jid)
    with db.session_scope() as s:
        job = s.get(Job, jid)
        assert job.status == "failed" and "unknown job kind 'mystery'" in job.error
