"""Real-browser end-to-end tests (Playwright + Chromium).

A session-scoped fixture starts a separate copy of the app (uvicorn subprocess) on a free port with a throwaway SQLite
database, the stand-in AI and test-only passwords. Production (Neon, the live site, the real accounts) is never touched.
Each test resets the test user's private copy first, so tests are independent.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx2 as httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
USERS = ["mo", "kit", "barak", "osama", "ds"]
E2E_USER = "ds"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def app_url():
    port = _free_port()
    tmp = tempfile.mkdtemp(prefix="nm-e2e-")
    env = {**os.environ,
           "LOCAL_DATABASE_URL": f"sqlite:///{tmp}/e2e.db", "AI_PROVIDER": "standin", "SESSION_SECRET": "e2e-secret",
           "ANTHROPIC_API_KEY": "", "DATABASE_URL": "", "USE_REMOTE_DB": "", "RENDER": "", "DISABLE_WORKER": "",
           "PASSWORD_E2E": ""}
    for u in USERS:
        env[f"PASSWORD_{u.upper()}"] = f"e2e-{u}"
    log = open(Path(tmp) / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            if httpx.get(url + "/healthz", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.3)
    else:
        proc.terminate()
        raise RuntimeError(f"app did not start; see {tmp}/server.log")
    yield url
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture()
def fresh(app_url):
    """Reset the test user's private copy before each test."""
    with httpx.Client(base_url=app_url, timeout=30) as c:
        c.post("/login", data={"email": f"{E2E_USER}@nestmed.demo", "password": f"e2e-{E2E_USER}"})
        assert c.post("/reset").status_code == 303
    return app_url


@pytest.fixture()
def ui(page, fresh):
    """Logged-in page helper."""
    page.set_default_timeout(15000)
    ui = UI(page, fresh)
    page.on("dialog", lambda d: d.accept() if ui.accept_dialogs else d.dismiss())   # confirm() prompts
    return ui


class UI:
    def __init__(self, page, base):
        self.page, self.base = page, base
        self.accept_dialogs = True

    def go(self, path):
        self.page.goto(self.base + path)

    def login(self, user=E2E_USER):
        self.go("/login")
        self.page.fill("#email", f"{user}@nestmed.demo")
        self.page.fill("#password", f"e2e-{user}")
        self.page.click("button:has-text('Log in')")
        self.page.wait_for_url("**/agency**")

    def role(self, label):
        with self.page.expect_navigation():
            self.page.select_option("#role", label=label)

    def open_patient(self, name):
        """Open a chart from the agency's All visits list (works in any role via direct search)."""
        self.go(f"/agency?tab=all&q={name.split()[-1]}")
        with self.page.expect_navigation():
            self.page.click(f"tr:has-text('{name}')")

    def wait_status(self, label, timeout=30000):
        """Wait (through the page's own polling reloads) until the status badge shows label."""
        self.page.locator("div.label:has-text('Status') + span", has_text=label).wait_for(timeout=timeout)


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    # Desktop-sized window tall enough to drag across a full code list without scrolling.
    return {**browser_context_args, "viewport": {"width": 1440, "height": 2400}}
