from sqlalchemy import select

from app import db
from app.models import Status, User, Visit
from tests.conftest import login, role


def kit_visit():
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == "kit"))
        v = s.scalar(select(Visit).where(Visit.agency_id == u.agency_id, Visit.seed_key == "v1"))
        return v.id, v.version


def test_login_required(client):
    r = client.get("/agency")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_bad_password(client):
    r = client.post("/login", data={"email": "mo@nestmed.demo", "password": "nope"})
    assert r.status_code == 401
    assert "incorrect" in r.text


def test_cannot_read_other_sandbox(client):
    login(client, "mo")
    vid, _ = kit_visit()
    assert client.get(f"/visits/{vid}").status_code == 404
    role(client, "CODER")
    assert client.get(f"/visits/{vid}").status_code == 404


def test_cannot_write_other_sandbox(client):
    login(client, "mo")
    vid, ver = kit_visit()
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": '[{"code":"E11.42"}]'})
    with db.session_scope() as s:
        assert s.get(Visit, vid).status == Status.CODER_REVIEW


def test_manager_reads_all_but_cannot_write(client):
    login(client, "mo")
    vid, ver = kit_visit()
    role(client, "MANAGER")
    assert client.get(f"/visits/{vid}").status_code == 200
    assert client.get("/manager").status_code == 200
    r = client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": '[{"code":"E11.42"}]'})
    with db.session_scope() as s:
        assert s.get(Visit, vid).status == Status.CODER_REVIEW
    assert client.post("/reset").status_code == 403


def test_role_guard(client):
    login(client, "mo")
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == "mo"))
        v = s.scalar(select(Visit).where(Visit.agency_id == u.agency_id, Visit.seed_key == "v1"))
        vid, ver = v.id, v.version
    role(client, "AGENCY")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": '[{"code":"E11.42"}]'})
    with db.session_scope() as s:
        assert s.get(Visit, vid).status == Status.CODER_REVIEW


def test_e2e_account_only_with_password_and_hidden_from_manager(client, monkeypatch):
    from app.seed.seed import ensure_users
    from app.views import agencies
    with db.session_scope() as s:
        assert s.scalar(select(User).where(User.key == "e2e")) is None      # not created without PASSWORD_E2E
    monkeypatch.setenv("PASSWORD_E2E", "pw-e2e")
    ensure_users()
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == "e2e"))
        assert u and u.email == "e2e@nestmed.demo" and u.agency.name == "E2E Test Agency (automated)"
        assert u.agency_id not in [a.id for a in agencies(s)]
        assert len(agencies(s)) == 5
    login(client, "mo")
    role(client, "MANAGER")
    page = client.get("/manager").text
    assert "E2E Test Agency" not in page and "of 110" in page
    assert "e2e@nestmed.demo" not in client.get("/login").text
