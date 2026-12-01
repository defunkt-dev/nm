"""Live-site smoke test. Run just before a demo (or after any deploy).

    .venv/bin/python scripts/smoke.py                 # default: the Render site
    .venv/bin/python scripts/smoke.py --url http://localhost:8000
    .venv/bin/python scripts/smoke.py --skip-flow     # logins + pages only, no AI calls

Reads passwords from the environment / nm/.env. All changes happen in the hidden automated-test account
(e2e@nestmed.demo, needs PASSWORD_E2E), which is reset at the start and the end; the five real accounts are only
logged into (read-only checks). The full flow calls real Claude (a few cents).
Exit code 0 = all checks passed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx2 as httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
DEFAULT_URL = "https://nestmed-coding-workflow.onrender.com"
REAL_USERS = ["mo", "kit", "barak", "osama", "ds"]
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""), flush=True)
    return ok


def client(base: str) -> httpx.Client:
    return httpx.Client(base_url=base, timeout=60)


def login(c: httpx.Client, key: str) -> bool:
    pw = os.getenv(f"PASSWORD_{key.upper()}", "")
    r = c.post("/login", data={"email": f"{key}@nestmed.demo", "password": pw})
    return r.status_code == 303 and r.headers.get("location") == "/"


def visit_id(c: httpx.Client, q: str) -> str:
    ids = re.findall(r"/visits/(\d+)'", c.get(f"/agency?tab=all&q={q}").text)
    return ids[0] if ids else ""


def status(c: httpx.Client, vid: str) -> dict:
    return c.get(f"/visits/{vid}/status.json").json()


def wait_status(c: httpx.Client, vid: str, leave: str, timeout: int = 150) -> str:
    t = time.time()
    while time.time() - t < timeout:
        st = status(c, vid)["status"]
        if st != leave:
            return st
        time.sleep(3)
    return status(c, vid)["status"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.getenv("SMOKE_URL", DEFAULT_URL))
    ap.add_argument("--skip-flow", action="store_true", help="skip the live Claude flow")
    ap.add_argument("--skip-real-logins", action="store_true",
                    help="don't check the five real accounts (e.g. in CI, where only the test account's password is set)")
    args = ap.parse_args()
    base = args.url.rstrip("/")
    print(f"Smoke test: {base}")

    # 1. wake the site (free hosting sleeps after ~15 min)
    t, up = time.time(), False
    while time.time() - t < 120 and not up:
        try:
            up = httpx.get(base + "/healthz", timeout=30).status_code == 200
        except httpx.HTTPError:
            time.sleep(5)
    check("site awake (/healthz)", up, f"{time.time() - t:.0f}s")
    if not up:
        return summary()

    # 2. real accounts: login + own copy + dashboard (read-only)
    for key in ([] if args.skip_real_logins else REAL_USERS):
        c = client(base)
        if not os.getenv(f"PASSWORD_{key.upper()}"):
            check(f"login {key}@", False, f"PASSWORD_{key.upper()} not set locally")
            continue
        ok = login(c, key)
        rows = len(re.findall(r"/visits/(\d+)'", c.get("/agency?tab=all").text)) if ok else 0
        check(f"login {key}@ + visits list + dashboard", ok and rows > 0 and c.get("/dashboard").status_code == 200,
              f"{rows} charts on page 1")
    bad = client(base).post("/login", data={"email": "mo@nestmed.demo", "password": "wrong-password"})
    check("wrong password refused", bad.status_code == 401)

    if args.skip_flow:
        return summary()

    # 3. full live flow in the hidden test account
    if not os.getenv("PASSWORD_E2E"):
        check("test account", False, "PASSWORD_E2E not set locally; add it to .env (and to Render)")
        return summary()
    c = client(base)
    ok = login(c, "e2e")
    if not check("login e2e@ (test account)", ok, "" if ok else "is PASSWORD_E2E set on Render?"):
        return summary()
    c.post("/reset")
    walter, evelyn = visit_id(c, "Hensley"), visit_id(c, "Marsh")
    check("test copy reset", status(c, walter)["status"] == "ON_HOLD" and status(c, evelyn)["status"] == "AWAITING_NURSE_NOTES")

    c.post(f"/visits/{evelyn}/nurse", data={"version": status(c, evelyn)["version"], "action": "submit",
                                            "notes": c.get("/samples/nurse-notes.txt").text, "nurse_name": "Jordan Pike, RN"})
    pdf = c.get("/samples/signed-f2f.pdf").content
    c.post(f"/visits/{walter}/hold/resolve", data={"version": status(c, walter)["version"], "note": "smoke test"},
           files={"files": ("signed-f2f.pdf", pdf, "application/pdf")})
    t = time.time()
    s_e, s_w = wait_status(c, evelyn, "PROCESSING"), wait_status(c, walter, "PROCESSING")
    check("live Claude: nurse notes → coder review", s_e == "CODER_REVIEW", f"{s_e}, {time.time() - t:.0f}s")
    check("live Claude: hold answered → coder review", s_w == "CODER_REVIEW", s_w)

    c.post("/role", data={"role": "CODER"})
    page = c.get(f"/visits/{walter}").text
    m = re.search(r"codes: (\[.*?\]),\s*coderCodes", page, re.S)
    codes = [x["code"] for x in json.loads(m.group(1))] if m else []
    check("AI codes present in coder editor", bool(codes), ", ".join(codes))
    payload = json.dumps([{"code": x} for x in codes])
    c.post(f"/visits/{walter}/codes", data={"version": status(c, walter)["version"], "action": "approve", "codes_json": payload})
    check("coder approve → QA review", status(c, walter)["status"] == "QA_REVIEW")
    c.post("/role", data={"role": "QA"})
    c.post(f"/visits/{walter}/qa", data={"version": status(c, walter)["version"], "action": "submit",
                                         "feedback": "smoke test", "codes_json": payload})
    final = wait_status(c, walter, "WRITING_TO_EMR", timeout=60)
    check("QA submit → EMR → ready to bill", final == "READY_TO_BILL", final)
    exp = c.get(f"/visits/{walter}/export.json")
    check("JSON export", exp.status_code == 200 and bool(json.loads(exp.text).get("codes")))
    c.post("/role", data={"role": "MANAGER"})
    mgr = c.get("/manager")
    listing = mgr.text.split("By agency", 1)[-1]          # the header shows the logged-in account's own agency name
    n_agencies = len(re.findall(r"location='\?[^']*agency=\d+", listing))
    check("manager view (5 agencies, test agency hidden)",
          mgr.status_code == 200 and "E2E Test Agency" not in listing and n_agencies == 5, f"{n_agencies} agencies listed")
    c.post("/role", data={"role": "AGENCY"})
    check("test copy reset at the end", c.post("/reset").status_code == 303)
    return summary()


def summary() -> int:
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed" + (" — ALL GOOD" if not failed else ""))
    for name, _, detail in failed:
        print(f"  FAILED: {name} {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
