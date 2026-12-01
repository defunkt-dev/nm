"""Exact-value tests aimed at the mutants that survived the first mutation run (scripts/mutate.py)."""
import dataclasses
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import select

from app import db, tat
from app.models import Event, Job, Role, Status, Visit
from app.rules.codes import blocking, evaluate
from app.rules.step2 import run_checks
from app.workflow import AI, Actor, StaleError, check_version, has_pending_job, log

SOC = date(2026, 11, 20)
BASE = {"readable": True, "signed": True, "signature_date": "2026-11-18", "primary_diagnosis": "HF",
        "home_care_recommended": True, "secondary_diagnoses": [{"text": "HTN", "quote": ""}]}


def c6(**kw):
    return next(c for c in run_checks({**BASE, **kw}, True, SOC, "SOC") if c.code == "C6")


# ---------------------------------------------------------------- step 2 messages
def test_missing_f2f_message_states_exact_window():
    assert "between 08/22/2026 and 12/20/2026" in c6(f2f_date=None).message


def test_f2f_on_soc_day_and_outside_window_wording():
    assert "F2F 11/20/2026 is 0 day(s) after SOC 11/20/2026." == c6(f2f_date="2026-11-20").message
    assert "is 1 day(s) before SOC" in c6(f2f_date="2026-11-19").message
    assert "is 91 days before the SOC date" in c6(f2f_date="2026-08-21").message
    assert "is 31 days after the SOC date" in c6(f2f_date="2026-12-21").message


def test_secondary_count_wording():
    c7 = lambda n: next(c for c in run_checks({**BASE, "secondary_diagnoses": [{"text": "x", "quote": ""}] * n}, True, SOC, "SOC")
                        if c.code == "C7").message  # noqa: E731
    assert c7(1) == "1 secondary diagnosis listed." and c7(2) == "2 secondary diagnoses listed."


# ---------------------------------------------------------------- code rules
def test_exactly_25_codes_is_allowed_at_rule_level():
    from app.codes_ref import search
    codes = [i.dotted for i in search("diabetes", limit=26, primary_only=True)]
    assert not [f for f in evaluate(codes[:25]) if f.kind == "too_many"]
    assert [f for f in evaluate(codes) if f.kind == "too_many"]


def test_blank_entries_ignored_not_flagged():
    fs = evaluate(["", "   ", "I50.9"])
    assert fs == []


def test_diabetes_variants_with_ckd():
    for dm in ("E11.9", "E11.8", "E11.69"):
        assert any(f.kind == "combination" and "E11.22" in f.message for f in evaluate([dm, "N18.30"])), dm
    assert not any(f.kind == "combination" for f in evaluate(["E11.42", "N18.30"]))   # already specific: no E11.22 nag


def test_hypertension_with_ckd_only():
    f = [f for f in evaluate(["I10", "N18.30"]) if f.kind == "combination"]
    assert len(f) == 1 and f[0].fixes == [{"action": "replace", "code": "I10", "with": "I12.9"}]
    assert not [f for f in evaluate(["I10", "E11.9"]) if f.kind == "combination"]


def test_make_primary_skips_invalid_and_non_primary_codes():
    f = next(f for f in evaluate(["R26.89", "NOTACODE", "Z79.4", "I50.9"]) if f.kind == "unpayable_primary")
    assert [x["code"] for x in f.fixes] == ["I50.9"]


def test_same_category_never_triggers_excludes1():
    assert not [f for f in evaluate(["E11.9", "E11.65"]) if f.kind == "excludes1"]
    assert [f for f in evaluate(["E11.9", "E10.9"]) if f.kind == "excludes1"]


def test_blocking_returns_only_blocks():
    fs = evaluate(["R26.89", "I10", "I50.9"])
    assert {f.kind for f in blocking(fs)} == {"unpayable_primary"}
    assert all(f.level == "block" for f in blocking(fs)) and any(f.level == "warn" for f in fs)


# ---------------------------------------------------------------- clock
T0 = datetime(2026, 11, 23, 6, 0)   # Monday 00:00 CT


def ev(h, clock):
    return NS(at=T0 + timedelta(hours=h), clock=clock, id=0)


def clock_at(h, evs=None):
    return tat.compute(evs or [ev(0, "start")], T0 + timedelta(hours=h))


def test_label_and_remaining_exact_boundaries():
    assert clock_at(1).label == "1h of 48h" and clock_at(59 / 60).label == "59m of 48h"
    assert clock_at(47).remaining_label == "1h left"
    assert clock_at(48).remaining_label == "0m left" and not clock_at(48).overdue


def test_resume_while_running_is_ignored():
    c = clock_at(5, [ev(0, "start"), ev(1, "resume"), ev(3, "pause")])
    assert c.state == "paused" and round(c.elapsed_hours, 6) == 3


def test_stopped_clock_is_never_due_soon():
    c = clock_at(50, [ev(0, "start"), ev(45, "stop")])
    assert c.state == "stopped" and not c.due_soon and c.remaining_label == ""


def test_open_hold_duration_and_business_hours_exact():
    bd = tat.breakdown([ev(0, "start"), ev(2, "pause")], T0 + timedelta(hours=7))
    assert bd.holds == [(T0 + timedelta(hours=2), None, 5 * 3600)] and bd.hold_s == 5 * 3600
    assert tat.business_hours_since(T0, T0 + timedelta(hours=2)) == 2.0


def test_breakdown_off_by_one_second_is_not_balanced():
    b = tat.Breakdown(None, None, 10.0, 9.0, 0.0, 0.0, [])
    assert not b.balanced
    assert tat.Breakdown(None, None, 10.0, 9.5, 0.0, 0.0, []).balanced


# ---------------------------------------------------------------- workflow
def test_check_version():
    v = NS(version=3)
    check_version(v, 3)
    check_version(v, None)
    with pytest.raises(StaleError):
        check_version(v, 2)


def test_actor_labels_and_immutability():
    assert AI.label == "AI" and Actor("System", Role.SYSTEM).label == "System"
    assert Actor("Mo", Role.CODER).label == "Mo (Coder)"
    with pytest.raises(dataclasses.FrozenInstanceError):
        Actor("Mo", Role.CODER).name = "x"


def test_log_uses_given_time_or_now():
    added = []
    s = NS(add=added.append)
    v = NS(agency_id=1, id=2)
    when = datetime(2026, 1, 1)
    log(s, v, AI, "t", "x", at=when)
    log(s, v, AI, "t", "y")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert added[0].at == when and abs((added[1].at - now).total_seconds()) < 5


def test_has_pending_job_only_for_queued_or_running_of_that_kind(client):
    from tests.conftest import login
    from tests.test_gaps import mo, vis
    login(client)
    vid, _ = vis("v1")
    with db.session_scope() as s:
        v = s.get(Visit, vid)
        assert not has_pending_job(s, v, "ai_process")
        for status in ("done", "failed"):
            s.add(Job(agency_id=v.agency_id, visit_id=vid, kind="ai_process", status=status))
        s.add(Job(agency_id=v.agency_id, visit_id=vid, kind="emr_write", status="queued"))
        s.flush()
        assert not has_pending_job(s, v, "ai_process") and has_pending_job(s, v, "emr_write")
        s.add(Job(agency_id=v.agency_id, visit_id=vid, kind="ai_process", status="running"))
        s.flush()
        assert has_pending_job(s, v, "ai_process")


def test_signed_but_undated_wording():
    c5 = lambda **kw: next(c for c in run_checks({**BASE, **kw}, True, SOC, "SOC") if c.code == "C5").message  # noqa: E731
    assert "is signed but not dated" in c5(signed=True, signature_date=None)
    assert "is not signed" in c5(signed=False, signature_date=None)


def test_dates_with_a_time_part_are_accepted():
    assert c6(f2f_date="2026-11-18T10:30:00").outcome == "pass"


def test_minutes_left_just_under_an_hour():
    assert clock_at(47 + 0.0009).remaining_label == "59m left"    # 0.9991h left → 59 whole minutes, never 60
