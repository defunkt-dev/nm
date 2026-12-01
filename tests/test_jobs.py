"""Background worker: recovery after restart, reset during processing, AI-failure flags (R-AI-04/05/08, R-RESET-03)."""
from datetime import timedelta

from sqlalchemy import select

from app import db
from app.ai import jobs
from app.models import Job, Status, User, Visit, utcnow
from app.pipeline import apply_results
from app.views import chart_context
from app.workflow import enqueue, transition
from tests.conftest import login, role


def mo_visit(key):
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == "mo"))
        return s.scalar(select(Visit).where(Visit.agency_id == u.agency_id, Visit.seed_key == key)).id


def submit_v4(client):
    vid = mo_visit("v4")
    with db.session_scope() as s:
        ver = s.get(Visit, vid).version
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40,
                                              "nurse_name": "Jordan Pike, RN"})
    return vid


def test_recover_requeues_stuck_running_job(client):
    login(client)
    vid = submit_v4(client)
    with db.session_scope() as s:
        job = s.scalar(select(Job).where(Job.visit_id == vid))
        job.status, job.locked_at = "running", utcnow() - timedelta(minutes=11)   # worker died mid-job (> 10 min)
        jid = job.id
    jobs.recover()
    with db.session_scope() as s:
        assert s.get(Job, jid).status == "queued"
    jobs.drain()
    with db.session_scope() as s:
        assert s.get(Visit, vid).status == Status.CODER_REVIEW


def test_recover_leaves_recent_running_job_alone(client):
    login(client)
    vid = submit_v4(client)
    with db.session_scope() as s:
        job = s.scalar(select(Job).where(Job.visit_id == vid))
        job.status, job.locked_at = "running", utcnow() - timedelta(minutes=9)    # still within 10 min: leave it
        jid = job.id
    jobs.recover()
    with db.session_scope() as s:
        assert s.get(Job, jid).status == "running"


def test_recover_enqueues_processing_chart_without_job(client):
    login(client)
    vid = submit_v4(client)
    with db.session_scope() as s:
        for j in s.scalars(select(Job).where(Job.visit_id == vid)).all():
            s.delete(j)                      # job row lost
    jobs.recover()
    with db.session_scope() as s:
        assert s.scalar(select(Job).where(Job.visit_id == vid, Job.status == "queued")) is not None
    jobs.recover()                           # idempotent: no duplicate job
    with db.session_scope() as s:
        assert len(s.scalars(select(Job).where(Job.visit_id == vid, Job.status == "queued")).all()) == 1


def test_result_discarded_when_visit_reset_during_processing(client, monkeypatch):
    login(client)
    vid = submit_v4(client)
    real = jobs.run_ai

    def slow_ai(*a, **kw):
        client.post("/reset")                # tester resets while the AI is still running
        return real(*a, **kw)

    monkeypatch.setattr(jobs, "run_ai", slow_ai)
    jobs.drain()
    with db.session_scope() as s:
        assert s.get(Visit, vid) is None     # old visit gone, nothing written to it
        assert s.scalar(select(Job).where(Job.visit_id == vid)) is None
    assert mo_visit("v4") != vid             # fresh seed visit exists


def test_result_discarded_when_chart_moved_on(client, monkeypatch):
    login(client)
    vid = submit_v4(client)
    real = jobs.run_ai

    def ai_then_version_bump(*a, **kw):
        out = real(*a, **kw)
        with db.session_scope() as s:
            s.get(Visit, vid).version += 1   # someone else changed the chart meanwhile
        return out

    monkeypatch.setattr(jobs, "run_ai", ai_then_version_bump)
    jobs.drain()
    with db.session_scope() as s:
        assert s.get(Visit, vid).status == Status.PROCESSING   # stale result not applied


def test_job_exception_marks_failed_and_worker_survives(client, monkeypatch):
    login(client)
    vid = submit_v4(client)
    monkeypatch.setattr(jobs, "run_ai", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("bug")))
    jobs.drain()
    with db.session_scope() as s:
        job = s.scalar(select(Job).where(Job.visit_id == vid))
        assert job.status == "failed" and "bug" in job.error


def _processing_visit():
    vid = mo_visit("v4")
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        transition(s, v, Status.PROCESSING)
    return vid


def test_ai_failure_flags_check_and_code_manually(client):
    login(client)
    vid = _processing_visit()
    bundle = {"provider": "claude", "model": "m", "has_physician_doc": True,
              "step2": None, "step2_error": "AIError: down", "step3": None, "step3_error": "AIError: down",
              "step2_attempts": 2, "step3_attempts": 2, "step2_ms": 0, "step3_ms": 0}
    with db.session_scope() as s:
        apply_results(s, s.get(Visit, vid), bundle)
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert v.status == Status.CODER_REVIEW and v.check_manually and v.code_manually
    page = client.get(f"/visits/{vid}").text
    assert "Check F2F manually" in page


def test_invalid_ai_code_dropped_and_flagged(client):
    login(client)
    vid = _processing_visit()
    f2f = {"readable": True, "signed": True, "signature_date": "2026-11-20", "f2f_date": "2026-11-20",
           "primary_diagnosis": "HF", "secondary_diagnoses": [{"text": "x", "quote": ""}], "home_care_recommended": True}
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        v.soc_date = v.soc_date.replace(year=2026, month=11, day=20)
        apply_results(s, v, {"provider": "t", "model": "", "has_physician_doc": True, "step2": f2f, "step2_error": "",
                             "step3": {"codes": [{"code": "XYZ.1", "diagnosis": "bogus", "evidence": []},
                                                 {"code": "I50.9", "diagnosis": "HF", "evidence": [{"source": "physician", "quote": "HF"}]},
                                                 {"code": "I50.9", "diagnosis": "dup", "evidence": []}],
                                       "nurse_only_conditions": [{"condition": "COPD", "quote": "uses inhaler"}]},
                             "step3_error": ""})
    from app.views import chart_context
    with db.session_scope() as s:
        ctx = chart_context(s, s.get(Visit, vid), "CODER")
        assert [c["code"] for c in ctx["working"]] == ["I50.9"]          # invalid dropped, duplicate removed
        assert [f.code for f in ctx["invalid_ai"]] == ["XYZ.1"]
        assert [f.text for f in ctx["nurse_only"]] == ["COPD"]
        assert [f.code for f in ctx["no_nurse_ev"]] == ["I50.9"]


def test_document_references_resolved_to_titles(client):
    """R-STEP2-02 / R-STEP3-01: "Document N" from the AI becomes that document's title; nurse quotes are labelled."""
    login(client)
    vid = _processing_visit()
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        soc = v.soc_date.isoformat()
        f2f = {"readable": True, "signed": True, "signature_date": soc, "signature_quote": "Signed by Dr X", "signature_doc": 2,
               "f2f_date": soc, "f2f_quote": "F2F on", "f2f_doc": 1, "primary_diagnosis": "HF", "primary_quote": "Primary: HF",
               "primary_doc": 1, "secondary_diagnoses": [{"text": "HTN", "quote": "HTN", "doc": 1}],
               "home_care_recommended": True, "home_care_quote": "home health", "home_care_doc": 99}   # 99: unknown
        apply_results(s, v, {"provider": "t", "model": "", "has_physician_doc": True, "step2_error": "", "step3_error": "",
                             "doc_titles": ["Physician order & F2F", "Hold response: signed.pdf"], "step2": f2f,
                             "step3": {"codes": [{"code": "I50.9", "evidence": [
                                 {"source": "physician", "document": 1, "quote": "Primary: HF"},
                                 {"source": "nurse", "document": None, "quote": "SOB on exertion"}]}],
                                 "nurse_only_conditions": []}})
    from app.models import CheckResult
    with db.session_scope() as s:
        docs = {c.check_code: c.document for c in s.scalars(select(CheckResult).where(CheckResult.visit_id == vid)).all()}
        assert docs["C5"] == "Hold response: signed.pdf" and docs["C3"] == "Physician order & F2F"
        assert docs["C4"] == ""                                  # unknown document number → not guessed
        ev = chart_context(s, s.get(Visit, vid), "CODER")["ai_codes"][0]["evidence"]
        assert ev == [{"source": "physician", "quote": "Primary: HF", "document": "Physician order & F2F"},
                      {"source": "nurse", "quote": "SOB on exertion", "document": "Nurse visit notes"}]
    role(client, "CODER")
    page = client.get(f"/visits/{vid}").text
    assert "“Signed by Dr X” <span class=\"not-italic text-slate-400\">— Hold response: signed.pdf</span>" in page
