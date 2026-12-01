"""DB-backed job queue + in-process worker thread (R-AI-04, R-AI-08, R-RESET-03)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import select, update

from app import db
from app.ai.base import get_provider
from app.models import Agency, Job, Status, Visit, utcnow
from app.pipeline import apply_results, emr_write, gather_inputs, run_ai
from app.workflow import has_pending_job, enqueue

log = logging.getLogger("jobs")
_wake = threading.Event()
_started = False
STUCK_AFTER = timedelta(minutes=10)


def wake() -> None:
    _wake.set()


def _claim() -> int | None:
    with db.session_scope() as s:
        job = s.scalars(select(Job).where(Job.status == "queued").order_by(Job.id).limit(1)).first()
        if not job:
            return None
        res = s.execute(update(Job).where(Job.id == job.id, Job.status == "queued")
                        .values(status="running", locked_at=utcnow(), attempts=Job.attempts + 1))
        return job.id if res.rowcount == 1 else None


def run_job(job_id: int) -> None:
    # 1) read inputs
    with db.session_scope() as s:
        job = s.get(Job, job_id)
        if not job:
            return
        visit = s.get(Visit, job.visit_id)
        if not visit:
            job.status = "done"
            return
        kind, visit_id, version = job.kind, visit.id, visit.version
        if kind == "ai_process":
            if visit.status != Status.PROCESSING:
                job.status = "done"
                return
            docs, nurse = gather_inputs(s, visit)
            soc, vtype = visit.soc_date, visit.visit_type
    try:
        if kind == "ai_process":
            # 2) slow AI calls outside any DB session
            bundle = run_ai(get_provider(), docs, nurse, soc, vtype)
            # 3) apply, unless the visit vanished (reset) or moved on meanwhile
            with db.session_scope() as s:
                visit = s.get(Visit, visit_id)
                job = s.get(Job, job_id)
                if not visit or not job or visit.status != Status.PROCESSING or visit.version != version:
                    if job:
                        job.status = "done"
                    return
                apply_results(s, visit, bundle)
                job.status = "done"
        elif kind == "emr_write":
            with db.session_scope() as s:
                visit = s.get(Visit, visit_id)
                job = s.get(Job, job_id)
                if visit and job and visit.status == Status.WRITING_TO_EMR:
                    agency = s.get(Agency, visit.agency_id)
                    emr_write(s, visit, simulate_failure=agency.simulate_emr_failure)
                if job:
                    job.status = "done"
    except Exception as e:  # never kill the worker
        log.exception("job %s failed", job_id)
        with db.session_scope() as s:
            job = s.get(Job, job_id)
            if job:
                job.status = "failed"
                job.error = f"{type(e).__name__}: {e}"[:2000]


def drain(max_jobs: int = 100) -> int:
    """Run all queued jobs synchronously (tests, seeding)."""
    n = 0
    while n < max_jobs:
        jid = _claim()
        if jid is None:
            break
        run_job(jid)
        n += 1
    return n


def recover() -> None:
    """Re-queue stuck jobs and PROCESSING / WRITING_TO_EMR charts without a pending job (R-AI-08)."""
    with db.session_scope() as s:
        cutoff = utcnow() - STUCK_AFTER
        s.execute(update(Job).where(Job.status == "running", Job.locked_at < cutoff).values(status="queued"))
        for v in s.scalars(select(Visit).where(Visit.status.in_([Status.PROCESSING, Status.WRITING_TO_EMR]))).all():
            kind = "ai_process" if v.status == Status.PROCESSING else "emr_write"
            if not has_pending_job(s, v, kind):
                enqueue(s, v, kind)


def _loop() -> None:
    last_recover = 0.0
    while True:
        try:
            if time.monotonic() - last_recover > 60:
                recover()
                last_recover = time.monotonic()
            jid = _claim()
            if jid is not None:
                # run each job in its own thread so one slow AI call doesn't block others
                threading.Thread(target=run_job, args=(jid,), daemon=True).start()
                continue
        except Exception:
            log.exception("worker loop error")
        _wake.wait(timeout=1.0)
        _wake.clear()


def start_worker() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, name="job-worker", daemon=True).start()
