"""State machine, event log and job queueing (R-STATE-*, R-HIST-*)."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Event, Job, Role, Status, Visit, utcnow

S = Status
ALLOWED: dict[str, set[str]] = {
    S.AWAITING_NURSE_NOTES: {S.PROCESSING},
    S.PROCESSING: {S.ON_HOLD, S.CODER_REVIEW},
    S.CODER_REVIEW: {S.ON_HOLD, S.QA_REVIEW},
    S.ON_HOLD: {S.PROCESSING},
    S.QA_REVIEW: {S.WRITING_TO_EMR},
    S.WRITING_TO_EMR: {S.READY_TO_BILL, S.EMR_WRITE_FAILED},
    S.EMR_WRITE_FAILED: {S.WRITING_TO_EMR},
    S.READY_TO_BILL: set(),
}


class WorkflowError(Exception):
    """Action not allowed (bad transition, stale page, validation)."""


class StaleError(WorkflowError):
    pass


@dataclass(frozen=True)
class Actor:
    name: str
    role: str

    @property
    def label(self) -> str:
        if self.role in (Role.AI, Role.SYSTEM):
            return Role.LABEL[self.role]
        return f"{self.name} ({Role.LABEL.get(self.role, self.role)})"


AI = Actor("AI", Role.AI)
SYSTEM = Actor("System", Role.SYSTEM)


def log(s: Session, visit: Visit | None, actor: Actor, type_: str, summary: str,
        detail: dict | None = None, clock: str = "", agency_id: int | None = None, at=None) -> Event:
    ev = Event(
        agency_id=agency_id if agency_id is not None else visit.agency_id,
        visit_id=visit.id if visit is not None else None,
        actor=actor.label, actor_role=actor.role, type=type_, summary=summary,
        detail=detail, clock=clock, at=at or utcnow(),
    )
    s.add(ev)
    return ev


def check_version(visit: Visit, expected_version: int | None) -> None:
    if expected_version is not None and int(expected_version) != visit.version:
        raise StaleError("This chart changed since you opened it. Refresh to see the latest.")


def transition(s: Session, visit: Visit, to: str, expected_version: int | None = None) -> None:
    check_version(visit, expected_version)
    if to not in ALLOWED.get(visit.status, set()):
        raise WorkflowError(
            f"Can't move this chart from {Status.LABEL[visit.status]} to {Status.LABEL[to]}."
        )
    visit.status = to
    visit.version += 1


def bump(visit: Visit, expected_version: int | None = None) -> None:
    """Edit without status change (e.g. saving codes) still bumps the version."""
    check_version(visit, expected_version)
    visit.version += 1


def enqueue(s: Session, visit: Visit, kind: str) -> Job:
    job = Job(agency_id=visit.agency_id, visit_id=visit.id, kind=kind)
    s.add(job)
    return job


def has_pending_job(s: Session, visit: Visit, kind: str) -> bool:
    return s.scalar(
        select(Job.id).where(Job.visit_id == visit.id, Job.kind == kind, Job.status.in_(["queued", "running"]))
    ) is not None
