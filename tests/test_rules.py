from datetime import date, datetime
from types import SimpleNamespace as E

from app import tat
from app.rules import qa
from app.rules.codes import evaluate
from app.rules.step2 import run_checks

SOC = date(2026, 11, 20)


def base(**kw):
    ex = {"readable": True, "signed": True, "signature_date": "2026-11-15", "f2f_date": "2026-11-14",
          "primary_diagnosis": "Heart failure", "secondary_diagnoses": [{"text": "HTN", "quote": ""}],
          "home_care_recommended": True}
    ex.update(kw)
    return ex


def outcome(checks, code):
    return next(c.outcome for c in checks if c.code == code)


def test_step2_all_pass():
    cs = run_checks(base(), True, SOC, "SOC")
    assert all(c.outcome == "pass" for c in cs)


def test_step2_each_hard_stop():
    assert run_checks(None, False, SOC, "SOC")[0].outcome == "stop"
    assert outcome(run_checks(base(readable=False), True, SOC, "SOC"), "C2") == "stop"
    assert outcome(run_checks(base(primary_diagnosis=None), True, SOC, "SOC"), "C3") == "stop"
    assert outcome(run_checks(base(home_care_recommended=False), True, SOC, "SOC"), "C4") == "stop"
    assert outcome(run_checks(base(signed=False), True, SOC, "SOC"), "C5") == "stop"
    assert outcome(run_checks(base(signature_date=None), True, SOC, "SOC"), "C5") == "stop"


def test_step2_window_boundaries():
    for d, exp in [("2026-08-22", "pass"), ("2026-08-21", "stop"), ("2026-12-20", "pass"), ("2026-12-21", "stop")]:
        assert outcome(run_checks(base(f2f_date=d), True, SOC, "SOC"), "C6") == exp, d
    assert outcome(run_checks(base(f2f_date="2026-01-01"), True, SOC, "Recert"), "C6") == "pass"


def test_step2_no_secondary_is_warning():
    cs = run_checks(base(secondary_diagnoses=[]), True, SOC, "SOC")
    assert outcome(cs, "C7") == "warn"
    assert not any(c.outcome == "stop" for c in cs)


def kinds(codes, notes=""):
    return [f.kind for f in evaluate(codes, notes)]


def test_code_rules():
    assert kinds([]) == ["empty"]
    assert "invalid" in kinds(["I50"])            # category, not billable
    assert "unpayable_primary" in kinds(["R26.89", "I50.9"])
    assert "unpayable_primary" not in kinds(["I50.9", "R26.89"])
    assert "duplicate" in kinds(["I50.9", "I50.9"])
    assert "combination" in kinds(["I50.9", "I10"])
    assert "combination" in kinds(["I10", "N18.30"])
    assert "excludes1" in kinds(["E11.9", "E10.9"])
    assert "laterality" in kinds(["I50.9", "M17.10"], "pain in the right knee")
    assert kinds(["I11.0", "I50.9"]) == []


def test_make_primary_fix_offered():
    f = next(f for f in evaluate(["R26.89", "I50.9"]) if f.kind == "unpayable_primary")
    assert f.fixes == [{"action": "make_primary", "code": "I50.9", "label": "Heart failure, unspecified"}]


def test_qa_score():
    assert qa.count_errors(["A", "B"], ["A", "B"]) == (0, 0)
    assert qa.count_errors(["I50.9", "E11.9"], ["E11.9", "I50.9"]) == (1, 0)     # sequencing only
    assert qa.count_errors(["I50.9", "E11.9"], ["I50.9", "E11.9", "I10"]) == (0, 1)
    assert qa.count_errors(["I50.9", "E11.9"], ["I50.9", "E11.42"]) == (0, 1)     # replaced
    assert qa.score(0, 1) == 98 and qa.score(1, 3) == 84 and qa.score(5, 40) == 0


def ev(at, clock):
    return E(at=at, clock=clock, id=0)


def test_tat_weekends_and_pause():
    # Fri 2026-11-27 12:00 CT = 18:00 UTC; Mon 2026-11-30 12:00 CT = 18:00 UTC
    start = datetime(2026, 11, 27, 18, 0)
    now = datetime(2026, 11, 30, 18, 0)
    c = tat.compute([ev(start, "start")], now)
    assert round(c.elapsed_hours) == 24          # 12h Fri + 12h Mon, weekend excluded
    c = tat.compute([ev(start, "start"), ev(datetime(2026, 11, 27, 20, 0), "pause")], now)
    assert c.state == "paused" and round(c.elapsed_hours) == 2
    c = tat.compute([ev(start, "start"), ev(datetime(2026, 11, 27, 20, 0), "pause"),
                     ev(datetime(2026, 11, 30, 16, 0), "resume"), ev(datetime(2026, 11, 30, 17, 0), "stop")], now)
    assert c.state == "stopped" and round(c.elapsed_hours) == 3


def test_tat_flags():
    start = datetime(2026, 11, 23, 6, 0)   # Mon 00:00 CT
    c = tat.compute([ev(start, "start")], datetime(2026, 11, 24, 22, 0))   # 40h
    assert c.due_soon and not c.overdue
    c = tat.compute([ev(start, "start")], datetime(2026, 11, 25, 8, 0))    # 50h
    assert c.overdue


def test_tat_dst():
    # US DST ends Sun 2026-11-01; Mon-Mon spanning it = 5 weekdays = 120h
    start = datetime(2026, 10, 26, 5, 0)   # Mon 00:00 CDT
    end = datetime(2026, 11, 2, 6, 0)      # Mon 00:00 CST
    assert round(tat.business_seconds(start, end) / 3600) == 120


def test_breakdown_adds_up_across_weekend_hold_and_dst():
    # start Fri Oct 30 2026 10:00 CDT (15:00Z); hold Fri 14:00 CDT -> Tue Nov 3 09:00 CST (spans weekend + DST end);
    # stop Tue 17:00 CST
    evs = [ev(datetime(2026, 10, 30, 15, 0), "start"), ev(datetime(2026, 10, 30, 19, 0), "pause"),
           ev(datetime(2026, 11, 3, 15, 0), "resume"), ev(datetime(2026, 11, 3, 23, 0), "stop")]
    bd = tat.breakdown(evs, datetime(2026, 11, 10))
    assert bd.balanced
    assert round(bd.nestmed_s / 3600) == 12        # 4h Fri + 8h Tue
    assert round(bd.weekend_s / 3600) == 0         # weekend fell inside the hold
    assert round(bd.hold_s / 3600) == 92           # Fri 19:00Z -> Tue 15:00Z
    assert round(bd.calendar_s / 3600) == 104
    c = tat.compute(evs, datetime(2026, 11, 10))
    assert round(c.elapsed_hours) == 12


def test_breakdown_running_over_weekend():
    evs = [ev(datetime(2026, 11, 27, 18, 0), "start")]          # Fri noon CT
    bd = tat.breakdown(evs, datetime(2026, 11, 30, 18, 0))        # Mon noon CT
    assert bd.balanced and round(bd.nestmed_s / 3600) == 24 and round(bd.weekend_s / 3600) == 48 and bd.hold_s == 0
