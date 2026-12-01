"""Exact dashboard numbers on a hand-built dataset, and the CSV / JSON exports."""
import csv
import io
import json
from datetime import date, datetime

from sqlalchemy import select

from app import db
from app.models import Agency, Event, Hold, HoldItem, Patient, QAReview, Status, User, Visit
from app.views import metrics, weekly_qa
from tests.conftest import login, role

# All times are naive UTC. Mon 2026-11-16 15:00Z = 09:00 CT.
MON = datetime(2026, 11, 16, 15, 0)


def ev(s, aid, vid, hours, clock, typ="x"):
    from datetime import timedelta
    s.add(Event(agency_id=aid, visit_id=vid, at=MON + timedelta(hours=hours), actor="t", actor_role="SYSTEM",
                type=typ, clock=clock))


def build_agency():
    """3 charts in a fresh agency:
    A: ready to bill, 10 business h, no hold, QA 98 (coder Ann)
    B: ready to bill, 60 business h total incl. a 20h hold -> worked 40h... see below, QA 90 (coder Bob)
    C: coder review, started Mon 09:00 CT, now Wed 15:00 CT -> 54h running -> overdue
    """
    with db.session_scope() as s:
        a = Agency(name="Metrics Test")
        s.add(a)
        s.flush()
        p = Patient(agency_id=a.id, name="P")
        s.add(p)
        s.flush()
        ids = []
        for status in (Status.READY_TO_BILL, Status.READY_TO_BILL, Status.CODER_REVIEW):
            v = Visit(agency_id=a.id, patient_id=p.id, soc_date=date(2026, 11, 16), status=status)
            s.add(v)
            s.flush()
            ids.append(v.id)
        A, B, C = ids
        ev(s, a.id, A, 0, "start"); ev(s, a.id, A, 10, "stop")                               # 10h
        ev(s, a.id, B, 0, "start"); ev(s, a.id, B, 4, "pause"); ev(s, a.id, B, 24, "resume")  # 4h + hold 20h
        ev(s, a.id, B, 44, "stop")                                                            # +20h = 24h worked
        ev(s, a.id, C, 0, "start")
        from datetime import timedelta
        h = Hold(agency_id=a.id, visit_id=B, source="CODER", status="resolved", sent_at=MON + timedelta(hours=4),
                 resolved_at=MON + timedelta(hours=24))
        h.items = [HoldItem(reason="NURSE_DOC_INCOMPLETE", note="n")]
        s.add(h)
        s.add(QAReview(agency_id=a.id, visit_id=A, coder_name="Ann", score=98, primary_errors=0, secondary_errors=1,
                       created_at=MON + timedelta(hours=10)))
        s.add(QAReview(agency_id=a.id, visit_id=B, coder_name="Bob", score=90, primary_errors=1, secondary_errors=0,
                       created_at=MON + timedelta(hours=44)))
        return a.id


def test_metrics_exact_numbers(client):
    aid = build_agency()
    now = datetime(2026, 11, 18, 21, 0)    # Wed 15:00 CT -> C has run 54 business hours
    with db.session_scope() as s:
        m = metrics(s, [aid], now=now, per_coder=True)
    assert m["total"] == 3 and m["ready_to_bill"] == 2
    assert m["status_counts"]["Ready to bill"] == 2 and m["status_counts"]["Coder review"] == 1
    assert round(m["avg_tat_done"], 1) == 17.0            # (10 + 24) / 2
    assert m["pct_within_48"] == 100
    assert m["overdue"] == 1 and m["due_soon"] == 0
    assert round(m["hold_rate"]) == 33                    # 1 of 3 started charts
    assert round(m["avg_hold_hours"], 1) == 20.0
    assert m["open_holds_by_reason"] == {}
    assert m["qa_avg"] == 94 and m["qa_pct_98"] == 50 and m["qa_count"] == 2
    assert (m["qa_primary_errors"], m["qa_secondary_errors"]) == (1, 1)
    assert m["per_coder"] == {"Ann": (98, 1), "Bob": (90, 1)}


def test_weekly_trend_exact(client):
    aid = build_agency()
    with db.session_scope() as s:
        t = weekly_qa(s, [aid], weeks=2, now=datetime(2026, 11, 25, 18, 0))
    assert [w.isoformat() for w in t["weeks"]] == ["2026-11-16", "2026-11-23"]
    assert t["overall"] == [(94.0, 2), None]
    assert t["coders"] == {"Ann": [(98.0, 1), None], "Bob": [(90.0, 1), None]}


def _ready_v1(client, drain):
    login(client)
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == "mo"))
        v = s.scalar(select(Visit).where(Visit.agency_id == u.agency_id, Visit.seed_key == "v1"))
        vid, ver = v.id, v.version
    role(client, "CODER")
    client.post(f"/visits/{vid}/codes", data={"version": ver, "action": "approve",
                                              "codes_json": json.dumps([{"code": "E11.42"}, {"code": "J44.9"}])})
    role(client, "QA")
    with db.session_scope() as s:
        ver = s.get(Visit, vid).version
    client.post(f"/visits/{vid}/qa", data={"version": ver, "action": "submit",
                                           "codes_json": json.dumps([{"code": "E11.42"}, {"code": "J44.9"}, {"code": "Z79.4"}])})
    drain()
    return vid


def test_json_export(client, drain):
    vid = _ready_v1(client, drain)
    r = client.get(f"/visits/{vid}/export.json")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = json.loads(r.text)
    assert data["patient"] == "Harold Brennan" and data["mrn"] == "MRN-10421" and data["visit_type"] == "SOC"
    assert [c["icd10"] for c in data["codes"]] == ["E11.42", "J44.9", "Z79.4"]     # QA's final list
    assert data["codes"][0]["role"] == "primary" and data["codes"][1]["role"] == "secondary"
    assert data["codes"][0]["description"] == "Type 2 diabetes mellitus with diabetic polyneuropathy"


def test_csv_export(client, drain):
    vid = _ready_v1(client, drain)
    rows = list(csv.DictReader(io.StringIO(client.get(f"/visits/{vid}/export.csv").text)))
    assert [r["icd10"] for r in rows] == ["E11.42", "J44.9", "Z79.4"] and rows[0]["position"] == "1"


def test_export_only_when_ready(client):
    login(client)
    with db.session_scope() as s:
        u = s.scalar(select(User).where(User.key == "mo"))
        vid = s.scalar(select(Visit).where(Visit.agency_id == u.agency_id, Visit.seed_key == "v1")).id
    assert client.get(f"/visits/{vid}/export.json").status_code == 404
    assert client.get(f"/visits/{vid}/export.xml").status_code == 404
