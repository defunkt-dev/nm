"""Tests written to cover requirements that had no specific test (see tests/traceability.py)."""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import config, db
from app.main import app
from app.models import (AIRun, Branch, CodeSet, Document, Event, HOLD_REASONS, Meta, Status, User, Visit, VISIT_TYPES)
from app.views import chart_context, local
from tests.conftest import login, role
from tests.test_gaps import branch, cj, mo, new_visit, st, vis

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- AI
def test_provider_selection(monkeypatch):
    from app.ai import base
    from app.ai.claude import ClaudeProvider
    from app.ai.standin import StandInProvider
    monkeypatch.setattr(config, "AI_PROVIDER", "claude")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    p = base.get_provider()
    assert isinstance(p, ClaudeProvider) and p.model == config.ANTHROPIC_MODEL == "claude-opus-5-5"
    assert p.client.timeout == 90 and p.client.max_retries == 0     # SDK retries off; the app retries once (R-AI-05)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    assert isinstance(base.get_provider(), StandInProvider)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(config, "AI_PROVIDER", "standin")
    assert isinstance(base.get_provider(), StandInProvider)


def test_prompts_guardrails():
    from app.ai.claude import CODE_SYSTEM, DATA_NOTE, F2F_SYSTEM
    assert DATA_NOTE in CODE_SYSTEM and DATA_NOTE in F2F_SYSTEM
    assert "acceptable as a Medicare" in CODE_SYSTEM and "never a manifestation code" in CODE_SYSTEM
    assert "Code only diagnoses confirmed in the physician documentation" in CODE_SYSTEM
    assert "nurse_only_conditions" in CODE_SYSTEM and "do not assign onset dates" in CODE_SYSTEM
    assert "supersedes an earlier one" in F2F_SYSTEM


def test_ai_runs_logged_without_api_key(client, drain, monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-" + "ant-" + "fake" * 8)   # built at runtime: no key-like literal in git
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        runs = s.scalars(select(AIRun).where(AIRun.visit_id == vid)).all()
        assert {r.step for r in runs} == {2, 3} and all(r.status == "ok" and r.provider for r in runs)
        blob = json.dumps([[r.error, r.output, r.model] for r in runs])
        assert "sk-ant" not in blob


# ---------------------------------------------------------------- auth
def test_five_accounts_and_emails(client):
    with db.session_scope() as s:
        users = s.scalars(select(User).order_by(User.id)).all()
        assert [(u.key, u.email) for u in users] == [(k, f"{k}@nestmed.demo") for k in ["mo", "kit", "barak", "osama", "ds"]]
        assert all(u.password_hash.startswith("$2") for u in users)       # bcrypt
        assert len({u.agency_id for u in users}) == 5                      # one private copy each


def test_passwords_from_env_and_rotation(client, monkeypatch):
    from app.seed.seed import ensure_users
    assert client.post("/login", data={"email": "kit@nestmed.demo", "password": "pw-kit"}).status_code == 303
    monkeypatch.setenv("PASSWORD_KIT", "rotated-pw")
    ensure_users()
    assert client.post("/login", data={"email": "kit@nestmed.demo", "password": "pw-kit"}).status_code == 401
    assert client.post("/login", data={"email": "kit@nestmed.demo", "password": "rotated-pw"}).status_code == 303
    gi = (ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in gi


def test_login_error_does_not_reveal_which_field(client):
    a = client.post("/login", data={"email": "nobody@nestmed.demo", "password": "x"})
    b = client.post("/login", data={"email": "mo@nestmed.demo", "password": "x"})
    assert a.status_code == b.status_code == 401
    msg = lambda r: re.search(r"rose-800[^>]*>([^<]+)<", r.text).group(1)  # noqa: E731
    assert msg(a) == msg(b) == "Email or password is incorrect."


def test_session_cookie_and_logout(client):
    r = client.post("/login", data={"email": "mo@nestmed.demo", "password": "pw-mo"})
    cookie = r.headers["set-cookie"].lower()
    assert "nm_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie and "max-age=43200" in cookie
    mw = next(m for m in app.user_middleware if m.cls.__name__ == "SessionMiddleware")
    assert mw.kwargs["https_only"] == config.IS_PROD and mw.kwargs["max_age"] == 12 * 3600
    assert client.post("/logout").headers["location"] == "/login"
    assert client.get("/agency").headers["location"] == "/login"


def test_same_account_logged_in_twice(client):
    with TestClient(app, follow_redirects=False) as other:
        login(client, "mo")
        login(other, "mo")
        assert client.get("/agency").status_code == other.get("/agency").status_code == 200


def test_no_signup_password_reset_or_sso(client):
    for path in ["/signup", "/register", "/password-reset", "/forgot-password", "/auth/google"]:
        assert client.get(path).status_code == 404


# ---------------------------------------------------------------- branches, lists, queues
def test_three_branches_with_contacts_per_agency(client):
    with db.session_scope() as s:
        for u in s.scalars(select(User)).all():
            bs = s.scalars(select(Branch).where(Branch.agency_id == u.agency_id)).all()
            assert [b.name for b in bs] == ["Birmingham East", "Huntsville", "Mobile"]
            assert all(b.contact_name and b.contact_phone for b in bs)


def test_coder_queue_sorted_by_urgency_with_badges_and_columns(client):
    login(client)
    role(client, "CODER")
    page = client.get("/coder").text
    assert page.index("Ruth Calloway") < page.index("Harold Brennan")   # 6h left before 28h left
    assert "Coded by" in page and "QA by" in page and "Received" in page and "Branch" in page
    assert "of 48h" in page                                              # clock chip on each row


def test_qa_queue_lists_only_qa_charts(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42")})
    role(client, "QA")
    page = client.get("/qa").text
    queue = page.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    assert "Harold Brennan" in queue and "Ruth Calloway" not in queue


def test_agency_action_needed_lists_holds(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/hold", data={"version": ver, "items_json": json.dumps(
        [{"reason": "NURSE_DOC_INCOMPLETE", "note": "Please send wound measurements", "code_ref": "L89.153"}])})
    role(client, "AGENCY")
    page = client.get("/agency?tab=action").text
    assert "Harold Brennan" in page and "Please send wound measurements" in page and "Nurse documentation incomplete" in page


def test_agency_list_hides_coder_columns(client):
    login(client)
    page = client.get("/agency?tab=all").text
    assert "Coded by" not in page and "QA by" not in page


# ---------------------------------------------------------------- coder
def test_codes_check_endpoint_live_rules(client):
    login(client)
    vid, _ = vis("v1")
    r = client.post(f"/visits/{vid}/codes/check", json={"codes": ["r26.89", "I50.9"]}).json()
    assert r["codes"][0] == {"code": "R26.89", "description": "Other abnormalities of gait and mobility", "primary_ok": False}
    assert any(f["kind"] == "unpayable_primary" for f in r["findings"])


def test_code_search_api(client):
    login(client)
    r = client.get("/api/codes?q=I50.9").json()
    assert r[0]["code"] == "I50.9" and r[0]["primary_ok"] and r[0]["group"].startswith("MMTA - Cardiac")
    assert all(x["primary_ok"] for x in client.get("/api/codes?q=gait&primary=1").json())


def test_coder_save_persists_without_status_change(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save",
                                              "codes_json": json.dumps([{"code": "E11.42", "note": "checked"}, {"code": "J44.9"}])})
    with db.session_scope() as s:
        ctx = chart_context(s, s.get(Visit, vid), "CODER")
        assert s.get(Visit, vid).status == Status.CODER_REVIEW
        assert [c["code"] for c in ctx["coder_codes"]] == ["E11.42", "J44.9"] and ctx["coder_codes"][0]["note"] == "checked"


def test_ai_suggestion_never_changes_after_coder_edits(client):
    login(client)
    vid, ver = vis("v1")
    with db.session_scope() as s:
        ai_before = [l.icd10 for l in s.scalars(select(CodeSet).where(CodeSet.visit_id == vid, CodeSet.source == "AI")).one().lines]
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "save", "codes_json": cj("I10")})
    with db.session_scope() as s:
        ai_after = [l.icd10 for l in s.scalars(select(CodeSet).where(CodeSet.visit_id == vid, CodeSet.source == "AI")).one().lines]
    assert ai_after == ai_before != ["I10"]


def test_coder_chart_shows_all_sections(client):
    login(client)
    vid, _ = vis("v2")
    role(client, "CODER")
    page = client.get(f"/visits/{vid}").text
    for text in ["Physician documentation", "Nurse visit notes", "Step 2 · F2F validation", "⚠️", "✅",
                 "Needs physician confirmation", "PHYSICIAN", "History", "Turnaround", "Calendar time"]:
        assert text in page, text
    assert "Primary diagnosis: Pressure ulcer of sacral region, stage 3" in page   # check quote shown


def test_max_25_codes():
    from app.rules.codes import evaluate
    from app.codes_ref import search
    many = [i.dotted for i in search("diabetes", limit=26)]
    assert len(many) == 26 and any(f.kind == "too_many" for f in evaluate(many))


def test_descriptions_are_official_not_ai_wording(client, drain, monkeypatch):
    from app.ai.standin import StandInProvider
    orig = StandInProvider.suggest_codes
    def wordy(self, *a, **kw):
        out = orig(self, *a, **kw)
        for c in out["codes"]:
            c["diagnosis"] = "AI's own wording"
        return out
    monkeypatch.setattr(StandInProvider, "suggest_codes", wordy)
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        codes = chart_context(s, s.get(Visit, vid), "CODER")["ai_codes"]
        assert codes and all(c["description"] != "AI's own wording" for c in codes)


def test_no_onset_dates_in_model():
    from app.models import CodeLine
    assert not [c for c in CodeLine.__table__.columns.keys() if "onset" in c or "exacerbation" in c]


# ---------------------------------------------------------------- QA
def _ready(client, drain, feedback="Missed hyperlipidemia", comment_on="E78.5"):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42", "J44.9")})
    role(client, "QA")
    client.post(f"/visits/{vid}/qa", data={"version": st(vid)[1], "action": "submit", "feedback": feedback,
                                           "codes_json": json.dumps([{"code": "E11.42"}, {"code": "J44.9"},
                                                                     {"code": comment_on, "qa_comment": "documented in note"}])})
    drain()
    return vid


def test_qa_comparison_and_ai_vs_final(client, drain):
    vid = _ready(client, drain)
    page = client.get(f"/visits/{vid}").text
    assert "AI vs final codes" in page and "AI suggested" in page and "QA final" in page and "✓ correct" in page


def test_coder_sees_qa_feedback_agency_does_not(client, drain):
    vid = _ready(client, drain)
    role(client, "CODER")
    page = client.get(f"/visits/{vid}").text
    assert "Missed hyperlipidemia" in page and "documented in note" in page
    role(client, "AGENCY")
    page = client.get(f"/visits/{vid}").text
    assert "Missed hyperlipidemia" not in page and "QA score" not in page


def test_agency_sees_final_codes_when_ready_and_clock_stopped(client, drain):
    vid = _ready(client, drain)
    role(client, "AGENCY")
    page = client.get(f"/visits/{vid}").text
    assert "Ready to bill" in page and "E11.42" in page and "E78.5" in page
    with db.session_scope() as s:
        assert chart_context(s, s.get(Visit, vid), "AGENCY")["clock"].state == "stopped"


def test_qa_verdicts():
    from app.rules.qa import verdicts
    v = verdicts(["I50.9", "E11.9", "I10"], ["I50.9", "E11.22", "I10"])
    assert v == {"I50.9": "correct", "E11.9": "wrong", "I10": "correct"}
    assert verdicts(["E11.9", "I50.9"], ["I50.9", "E11.9"]) == {"E11.9": "wrong", "I50.9": "wrong"}


def test_qa_cannot_place_hold(client):
    login(client)
    vid, ver = vis("v1")
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": cj("E11.42")})
    role(client, "QA")
    client.post(f"/visits/{vid}/hold", data={"version": st(vid)[1], "items_json": json.dumps([{"reason": "OTHER", "note": "x"}])})
    assert st(vid)[0] == Status.QA_REVIEW


# ---------------------------------------------------------------- holds
def test_one_submit_resolves_all_items(client, drain):
    login(client)
    vid = new_visit(client, physician_text="Physician: Dr X\nPhysician signature: _____", name="All Items")
    client.post(f"/visits/{vid}/nurse", data={"version": st(vid)[1], "action": "submit", "notes": "y" * 40, "nurse_name": "N"})
    drain()
    client.post(f"/visits/{vid}/hold/resolve", data={"version": st(vid)[1], "response_text": (
        "Primary diagnosis: Heart failure\nSecondary diagnoses:\n- Hypertension\n\n"
        "Face-to-face encounter date: 11/18/2026\nI recommend home health nursing.\n"
        "Electronically signed by Dr X on 11/19/2026")})
    drain()
    assert st(vid)[0] == Status.CODER_REVIEW


def test_hold_reason_list_is_fixed():
    assert [k for k, _ in HOLD_REASONS] == ["PHYSICIAN_NOTE_MISSING", "DOCUMENT_UNREADABLE", "PRIMARY_DX_MISSING",
                                             "HOME_CARE_NOT_RECOMMENDED", "F2F_NOT_SIGNED", "F2F_OUT_OF_WINDOW",
                                             "NURSE_DOC_INCOMPLETE", "PHYSICIAN_CONFIRMATION", "DX_CLARIFICATION", "OTHER"]


# ---------------------------------------------------------------- step 1
def test_new_visit_stores_fields_and_multiple_documents(client):
    login(client)
    from app.pdfutil import make_pdf
    vid = new_visit(client, physician_text="Pasted referral", name="Field Test",
                    physician_file=("f2f.pdf", make_pdf("F2F"), "application/pdf"))
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert (v.visit_type, v.soc_date.isoformat(), v.nurse_name, v.branch_id) == ("SOC", "2026-11-20", "N Nurse", branch())
        assert v.nurse_visit_date == v.soc_date and v.status == Status.AWAITING_NURSE_NOTES
        docs = s.scalars(select(Document).where(Document.visit_id == vid)).all()
        assert sorted(d.source for d in docs) == ["paste", "upload"]
        assert next(d for d in docs if d.source == "upload").data.startswith(b"%PDF")    # bytes stored in the DB
    assert set(VISIT_TYPES) == {"SOC", "ROC", "Recert", "SCIC"}


def test_nurse_name_required_and_no_nurse_login(client):
    login(client)
    vid, ver = vis("v4")
    with db.session_scope() as s:
        s.get(Visit, vid).nurse_name = ""
    client.post(f"/visits/{vid}/nurse", data={"version": st(vid)[1], "action": "submit", "notes": "x" * 40, "nurse_name": ""})
    assert st(vid)[0] == Status.AWAITING_NURSE_NOTES
    assert "nurse" not in [k for k, _ in config.USERS]


# ---------------------------------------------------------------- state machine
def test_status_list_and_allowed_transitions():
    from app.workflow import ALLOWED
    S = Status
    assert S.ALL == ["AWAITING_NURSE_NOTES", "PROCESSING", "ON_HOLD", "CODER_REVIEW", "QA_REVIEW", "WRITING_TO_EMR",
                     "EMR_WRITE_FAILED", "READY_TO_BILL"]
    assert ALLOWED == {
        S.AWAITING_NURSE_NOTES: {S.PROCESSING}, S.PROCESSING: {S.ON_HOLD, S.CODER_REVIEW},
        S.CODER_REVIEW: {S.ON_HOLD, S.QA_REVIEW}, S.ON_HOLD: {S.PROCESSING}, S.QA_REVIEW: {S.WRITING_TO_EMR},
        S.WRITING_TO_EMR: {S.READY_TO_BILL, S.EMR_WRITE_FAILED}, S.EMR_WRITE_FAILED: {S.WRITING_TO_EMR},
        S.READY_TO_BILL: set()}


def test_disallowed_transitions_rejected():
    import pytest
    from app.workflow import ALLOWED, WorkflowError, transition
    class V:  # minimal stand-in for a visit
        def __init__(self, st): self.status, self.version = st, 1
    for frm in Status.ALL:
        for to in Status.ALL:
            v = V(frm)
            if to in ALLOWED[frm]:
                transition(None, v, to)
                assert v.status == to and v.version == 2
            else:
                with pytest.raises(WorkflowError):
                    transition(None, v, to)


# ---------------------------------------------------------------- history, reset, roles
def test_history_entries_roles_clock_and_append_only(client, drain):
    login(client)
    vid, ver = vis("v4")
    client.post(f"/visits/{vid}/nurse", data={"version": ver, "action": "submit", "notes": "x" * 40, "nurse_name": "N"})
    drain()
    with db.session_scope() as s:
        before = [(e.id, e.summary, e.at) for e in s.scalars(select(Event).where(Event.visit_id == vid)).all()]
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": st(vid)[1], "action": "approve", "codes_json": cj("I50.32")})
    with db.session_scope() as s:
        evs = s.scalars(select(Event).where(Event.visit_id == vid).order_by(Event.id)).all()
        assert [(e.id, e.summary, e.at) for e in evs][:len(before)] == before         # nothing rewritten
        types = [e.type for e in evs]
        for t in ["visit_created", "document_uploaded", "nurse_submitted", "step2", "step3", "to_coder", "approved"]:
            assert t in types, t
        assert next(e for e in evs if e.type == "nurse_submitted").clock == "start"
        assert next(e for e in evs if e.type == "approved").actor == "Mo (Coder)"
    page = client.get(f"/visits/{vid}").text
    assert "clock started" in page and "Mo (Coder)" in page
    role(client, "AGENCY")
    assert "AI suggested" not in client.get(f"/visits/{vid}").text.split("History", 1)[1]   # internal entry hidden


def test_reset_logged_and_never_calls_ai(client, monkeypatch):
    from app.ai import base
    monkeypatch.setattr(base, "get_provider", lambda: (_ for _ in ()).throw(AssertionError("AI called during reset")))
    import app.ai.standin as standin
    monkeypatch.setattr(standin.StandInProvider, "extract_f2f", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))
    login(client)
    assert client.post("/reset").status_code == 303
    with db.session_scope() as s:
        assert s.scalar(select(Event).where(Event.agency_id == mo().agency_id, Event.type == "reset")) is not None


def test_default_role_and_switcher(client):
    login(client)
    page = client.get("/agency").text
    assert re.search(r'<option value="AGENCY" selected>Agency</option>', page)
    for label in ["Coder", "QA", "Manager"]:
        assert f">{label}</option>" in page
    role(client, "QA")
    assert '<option value="QA" selected>QA</option>' in client.get("/qa").text


# ---------------------------------------------------------------- seed
def test_sample_documents(client):
    login(client)
    pdf = client.get("/samples/signed-f2f.pdf")
    from app.pdfutil import extract_text
    assert pdf.content.startswith(b"%PDF") and "Electronically signed by Marcus Feld" in extract_text(pdf.content)
    assert "SOC visit" in client.get("/samples/nurse-notes.txt").text


def test_seed_clock_values_are_realistic(client):
    with db.session_scope() as s:
        get = lambda k: s.scalar(select(Visit).where(Visit.agency_id == mo().agency_id, Visit.seed_key == k))  # noqa: E731
        c1 = chart_context(s, get("v1"), "CODER")["clock"]
        c2 = chart_context(s, get("v2"), "CODER")["clock"]
        c3 = chart_context(s, get("v3"), "CODER")["clock"]
        assert c1.state == "running" and not c1.due_soon and 19 <= c1.elapsed_hours <= 21
        assert c2.due_soon and 41 <= c2.elapsed_hours <= 43
        assert c3.state == "paused"


def test_seed_uses_saved_claude_results():
    data = json.loads((ROOT / "app" / "seed" / "precomputed.json").read_text())
    assert set(data) == {"v1", "v2", "v3"} and all(b["provider"] == "claude" for b in data.values())
    assert data["v3"]["step3"] is None                                   # hard stop: coding skipped


# ---------------------------------------------------------------- platform
def test_database_selection_by_environment():
    code = "from app import config; print(config.DATABASE_URL)"
    env = {**os.environ, "DATABASE_URL": "postgresql://u:p@neon/db", "RENDER": "true", "LOCAL_DATABASE_URL": ""}
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True).stdout.strip()
    assert out == "postgresql://u:p@neon/db"
    env = {**os.environ, "DATABASE_URL": "postgresql://u:p@neon/db", "RENDER": "", "USE_REMOTE_DB": "", "LOCAL_DATABASE_URL": ""}
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True).stdout.strip()
    assert out.startswith("sqlite:///") and out.endswith("local.db")


def test_postgres_engine_options(monkeypatch):
    from app import db as dbmod
    seen = {}
    monkeypatch.setattr(dbmod, "create_engine", lambda url, **kw: seen.update(url=url, **kw) or "engine")
    dbmod.make_engine("postgres://u:p@host/db")
    assert seen["url"] == "postgresql+psycopg://u:p@host/db"
    assert seen["pool_pre_ping"] is True and seen["connect_args"] == {"prepare_threshold": None}


def test_schema_version_mismatch_rebuilds(client):
    from app.seed.seed import ensure_schema, ensure_users
    from app.models import SCHEMA_VERSION
    with db.session_scope() as s:
        s.get(Meta, "schema_version").value = "0"
    ensure_schema()
    ensure_users()
    with db.session_scope() as s:
        assert s.get(Meta, "schema_version").value == SCHEMA_VERSION
        assert len(s.scalars(select(Visit)).all()) == 110


def test_render_blueprint():
    text = (ROOT / "render.yaml").read_text()
    assert "region: virginia" in text and "plan: free" in text and "healthCheckPath: /healthz" in text
    assert re.search(r'PYTHON_VERSION\s*\n\s*value: "3\.13', text)
    for key in ["DATABASE_URL", "ANTHROPIC_API_KEY", "PASSWORD_MO", "PASSWORD_KIT", "PASSWORD_BARAK", "PASSWORD_OSAMA",
                "PASSWORD_DS"]:
        assert re.search(rf"key: {key}\b.*\n\s*sync: false", text), key
    assert "generateValue: true" in text.split("SESSION_SECRET", 1)[1][:60]


def test_no_secrets_committed():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    assert ".env" not in files and "local.db" not in files and not any(f.startswith("zips/") for f in files)
    for f in files:
        p = ROOT / f
        if p.suffix in {".py", ".md", ".yaml", ".yml", ".html", ".js", ".txt", ".example", ".ini", ".json"} and p.exists():
            assert not re.search(r"sk-ant-[A-Za-z0-9_-]{20,}|npg_[A-Za-z0-9]{8,}|postgresql://[^\s:]+:[^\s@]{8,}@", p.read_text(errors="ignore")), f


def test_demo_banner_and_central_time(client):
    login(client)
    assert "Demo — fictional data only" in client.get("/agency").text
    assert local(datetime(2026, 1, 15, 18, 30)) == "Jan 15, 12:30 PM CT"         # CST
    assert local(datetime(2026, 7, 15, 17, 30)) == "Jul 15, 12:30 PM CT"         # CDT


def test_page_response_times(client):
    login(client)
    vid, _ = vis("v2")
    role(client, "CODER")
    for path in ["/agency?tab=all", "/coder", "/dashboard", f"/visits/{vid}"]:
        t = time.perf_counter()
        assert client.get(path).status_code == 200
        assert time.perf_counter() - t < 1.0, path
    role(client, "MANAGER")
    t = time.perf_counter()
    client.get("/manager")
    assert time.perf_counter() - t < 1.5                                          # 110 charts across 5 agencies


def test_friendly_error_and_empty_states(client, monkeypatch):
    login(client)
    r = client.get("/visits/999999")
    assert r.status_code == 404 and "Chart not found." in r.text and "Traceback" not in r.text
    assert client.get("/no/such/page").status_code == 404
    assert "No charts match." in client.get("/agency?tab=all&q=zzzznobody").text
    import app.routes.web as web
    with TestClient(app, raise_server_exceptions=False, follow_redirects=False) as c2:
        login(c2)
        monkeypatch.setattr(web, "metrics", lambda *a, **k: 1 / 0)
        r = c2.get("/dashboard")
        assert r.status_code == 500 and "Something went wrong" in r.text and "ZeroDivisionError" not in r.text


def test_dropdown_chevron_and_turnaround_card_css(client):
    css = (ROOT / "app" / "static" / "app.css").read_text()
    assert "select.input" in css and "appearance:none" in css
    login(client)
    vid, _ = vis("v1")
    page = client.get(f"/visits/{vid}").text
    assert "lg:grid-cols-3 mb-5 items-stretch" in page and "h-full flex flex-col" in page   # equal-height pair


def test_docs_exist_and_cross_linked():
    readme = (ROOT / "README.md").read_text()
    for doc in ["ARCHITECTURE.md", "DATA_MODEL.md", "requirements.md", "plan.md", "WRITEUP.md", "DEMO.md"]:
        assert (ROOT / doc).exists() and f"]({doc})" in readme, doc
