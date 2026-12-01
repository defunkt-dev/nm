"""Schema management, users/agencies, per-sandbox demo data and reset (R-SEED-*, R-RESET-*, R-PLAT-10)."""
from __future__ import annotations

import json
import logging
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import bcrypt
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import config, db
from app.models import (SCHEMA_VERSION, Agency, Base, Branch, Document, Event, Hold, Job, Meta, Patient, Status,
                        User, Visit, utcnow)
from app.seed.history import AGENCY_NAMES, BRANCHES, seed_history
from app.pdfutil import make_pdf
from app.seed import content
from app.workflow import SYSTEM, Actor, log, transition

logger = logging.getLogger("seed")
PRECOMPUTED = Path(__file__).resolve().parent / "precomputed.json"


# ------------------------------------------------------------------ schema
def ensure_schema() -> None:
    eng = db.engine
    Base.metadata.create_all(eng)
    with db.session_scope() as s:
        row = s.get(Meta, "schema_version")
        current = row.value if row else None
    if current != SCHEMA_VERSION:
        if current is not None:
            logger.warning("schema version %s -> %s: rebuilding demo database", current, SCHEMA_VERSION)
            Base.metadata.drop_all(eng)
            Base.metadata.create_all(eng)
        with db.session_scope() as s:
            m = s.get(Meta, "schema_version")
            if m:
                m.value = SCHEMA_VERSION
            else:
                s.add(Meta(key="schema_version", value=SCHEMA_VERSION))


def hash_pw(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def ensure_users() -> None:
    with db.session_scope() as s:
        for key, name in config.all_users():
            user = s.scalar(select(User).where(User.key == key))
            pw = config.user_password(key)
            if user is None:
                agency = Agency(name=AGENCY_NAMES.get(key, f"{name}'s Agency"))
                s.add(agency)
                s.flush()
                for bname, contact, phone in BRANCHES:
                    s.add(Branch(agency_id=agency.id, name=bname, contact_name=contact, contact_phone=phone))
                s.flush()
                user = User(agency_id=agency.id, key=key, name=name, email=f"{key}@nestmed.demo",
                            password_hash=hash_pw(pw or secrets.token_urlsafe(24)))
                s.add(user)
                s.flush()
                if not pw:
                    logger.warning("PASSWORD_%s not set: %s cannot log in", key.upper(), key)
            elif pw and not bcrypt.checkpw(pw.encode(), user.password_hash.encode()):
                user.password_hash = hash_pw(pw)   # password rotated via env
            has_visits = s.scalar(select(Visit.id).where(Visit.agency_id == user.agency_id).limit(1))
            if not has_visits:
                seed_agency(s, user.agency_id)


# ------------------------------------------------------------------ time helpers
def business_ago(now: datetime, hours: float) -> datetime:
    """Naive-UTC time `hours` business hours (Mon-Fri, US Central) before now."""
    t = now
    remaining = hours * 3600
    step = 900  # 15 min
    while remaining > 0:
        prev = t - timedelta(seconds=step)
        local = prev.replace(tzinfo=timezone.utc).astimezone(config.TZ)
        if local.weekday() < 5:
            remaining -= step
        t = prev
    return t


def local_today(now: datetime) -> date:
    return now.replace(tzinfo=timezone.utc).astimezone(config.TZ).date()


def _fmt(d: date) -> str:
    return d.strftime("%m/%d/%Y")


def fill(template: str, soc: date, f2f: date, signed: date | None, today: date) -> str:
    return template.format(soc=_fmt(soc), f2f=_fmt(f2f), signed=_fmt(signed) if signed else "", today=_fmt(today))


def visit_dates(spec: dict, today: date) -> tuple[date, date, date | None]:
    soc = today + timedelta(days=spec["soc"])
    f2f = soc + timedelta(days=spec["f2f"])
    signed = f2f + timedelta(days=spec["signed"]) if spec["signed"] is not None else None
    return soc, f2f, signed


def sample_signed_f2f(now: datetime | None = None) -> tuple[str, bytes]:
    now = now or utcnow()
    today = local_today(now)
    spec = content.VISITS[2]
    soc, f2f, _ = visit_dates(spec, today)
    text = fill(content.V3_SIGNED_F2F, soc, f2f, None, today)
    return text, make_pdf(text, "Signed F2F - Walter Hensley")


# ------------------------------------------------------------------ seeding
def _precomputed() -> dict:
    if PRECOMPUTED.exists():
        return json.loads(PRECOMPUTED.read_text())
    return {}


def seed_agency(s: Session, agency_id: int, now: datetime | None = None) -> None:
    from app.ai.standin import StandInProvider
    from app.pipeline import apply_results, gather_inputs, run_ai

    now = now or utcnow()
    today = local_today(now)
    pre = _precomputed()
    branch_ids = [b for b in s.scalars(select(Branch.id).where(Branch.agency_id == agency_id).order_by(Branch.id)).all()]
    seed_history(s, agency_id, branch_ids, now)
    for i, spec in enumerate(content.VISITS):
        soc, f2f, signed = visit_dates(spec, today)
        name, dob, mrn = spec["patient"]
        patient = Patient(agency_id=agency_id, name=name, dob=date.fromisoformat(dob), mrn=mrn)
        s.add(patient)
        s.flush()
        started = business_ago(now, spec["clock_started_bh_ago"]) if spec["clock_started_bh_ago"] else None
        created_at = (started or now) - timedelta(hours=3)
        visit = Visit(agency_id=agency_id, patient_id=patient.id, visit_type="SOC", soc_date=soc,
                      physician_name=spec["physician"], nurse_name=spec["nurse"], nurse_visit_date=soc,
                      seed_key=spec["key"], created_at=created_at, branch_id=branch_ids[i % len(branch_ids)],
                      received_at=started)
        s.add(visit)
        s.flush()
        agency_actor = Actor("Agency staff", "AGENCY")
        log(s, visit, agency_actor, "visit_created", f"Visit created ({visit.visit_type}, SOC {_fmt(soc)}).", at=created_at)
        ptext = fill(spec["physician_doc"], soc, f2f, signed, today)
        s.add(Document(agency_id=agency_id, visit_id=visit.id, kind="physician", source="upload",
                       title="Physician order & F2F", filename=f"physician-f2f-{mrn}.pdf", mime="application/pdf",
                       data=make_pdf(ptext, "Physician order & F2F"), text=ptext, uploaded_by="Agency staff",
                       created_at=created_at))
        log(s, visit, agency_actor, "document_uploaded", "Physician order & F2F uploaded.", at=created_at)
        if spec["nurse_notes"] is None:
            continue
        s.add(Document(agency_id=agency_id, visit_id=visit.id, kind="nurse_note", source="typed",
                       title="Nurse visit notes", text=spec["nurse_notes"], uploaded_by=spec["nurse"],
                       created_at=started))
        transition(s, visit, Status.PROCESSING)
        log(s, visit, Actor(spec["nurse"], "AGENCY"), "nurse_submitted",
            "Nurse notes submitted — visit complete.", clock="start", at=started)
        s.flush()
        bundle = pre.get(spec["key"])
        if bundle is None:
            docs, nurse = gather_inputs(s, visit)
            bundle = run_ai(StandInProvider(), docs, nurse, soc, "SOC")
        apply_results(s, visit, bundle, now=started + timedelta(minutes=2))
    log(s, None, SYSTEM, "seeded", "Demo data loaded.", agency_id=agency_id, at=now)


def reset_agency(agency_id: int, actor: Actor) -> None:
    """R-RESET-01..04: wipe this sandbox only, cancel its jobs, reload seed (precomputed, no Claude call)."""
    with db.session_scope() as s:
        s.execute(delete(Job).where(Job.agency_id == agency_id))
        s.execute(delete(Event).where(Event.agency_id == agency_id))
        for v in s.scalars(select(Visit).where(Visit.agency_id == agency_id)).all():
            s.delete(v)
        s.flush()
        s.execute(delete(Patient).where(Patient.agency_id == agency_id))
        agency = s.get(Agency, agency_id)
        agency.simulate_emr_failure = False
        s.flush()
        seed_agency(s, agency_id)
        log(s, None, actor, "reset", f"Demo reset by {actor.name}.", agency_id=agency_id)
