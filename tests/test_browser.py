"""Browser-level checks: run the real page scripts in jsdom (skipped if node/jsdom are not installed)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from app import db
from app.models import Status, User, Visit
from tests.conftest import login, role

JS = Path(__file__).parent / "js"
STATIC = Path(__file__).parent.parent / "app" / "static"
pytestmark = pytest.mark.skipif(not shutil.which("node") or not (JS / "node_modules" / "jsdom").exists(),
                                reason="node + jsdom not installed (cd tests/js && npm i)")


def run_page(html: str, tmp_path) -> dict:
    p = tmp_path / "page.html"
    p.write_text(html)
    out = subprocess.run(["node", str(JS / "page_check.js"), str(p), str(STATIC)], capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def v1(client):
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == "mo"))
        v = s.scalar(select(Visit).where(Visit.agency_id == u.agency_id, Visit.seed_key == "v1"))
        return v.id, v.version


def test_coder_editor_starts_and_submits_codes(client, tmp_path):
    login(client)
    vid, _ = v1(client)
    role(client, "CODER")
    r = run_page(client.get(f"/visits/{vid}").text, tmp_path)
    assert r["errors"] == [], r["errors"]
    assert r["editor"] and r["rows"] >= 1 and r["hold"] and r["docview"]
    sent = json.loads(r["submitted"])
    assert len(sent) == r["rows"] and sent[0]["code"]


def test_qa_editor_starts(client, tmp_path):
    login(client)
    vid, ver = v1(client)
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve", "codes_json": '[{"code":"E11.42"}]'})
    role(client, "QA")
    r = run_page(client.get(f"/visits/{vid}").text, tmp_path)
    assert r["errors"] == [] and r["editor"] and r["search"] and json.loads(r["submitted"])[0]["code"] == "E11.42"


def test_missing_code_list_never_wipes_codes(client):
    login(client)
    vid, ver = v1(client)
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve"})   # no codes_json at all
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert v.status == Status.CODER_REVIEW
    page = client.get(f"/visits/{vid}").text
    assert "E11.42" in page
