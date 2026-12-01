"""Data model (plan §3). All timestamps are naive UTC."""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

SCHEMA_VERSION = "3"


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---- enums as plain strings -------------------------------------------------
class Status:
    AWAITING_NURSE_NOTES = "AWAITING_NURSE_NOTES"
    PROCESSING = "PROCESSING"
    ON_HOLD = "ON_HOLD"
    CODER_REVIEW = "CODER_REVIEW"
    QA_REVIEW = "QA_REVIEW"
    WRITING_TO_EMR = "WRITING_TO_EMR"
    EMR_WRITE_FAILED = "EMR_WRITE_FAILED"
    READY_TO_BILL = "READY_TO_BILL"

    ALL = [AWAITING_NURSE_NOTES, PROCESSING, ON_HOLD, CODER_REVIEW, QA_REVIEW, WRITING_TO_EMR,
           EMR_WRITE_FAILED, READY_TO_BILL]
    LABEL = {
        AWAITING_NURSE_NOTES: "Awaiting nurse notes",
        PROCESSING: "Processing",
        ON_HOLD: "On hold",
        CODER_REVIEW: "Coder review",
        QA_REVIEW: "QA review",
        WRITING_TO_EMR: "Writing to EMR",
        EMR_WRITE_FAILED: "EMR write failed",
        READY_TO_BILL: "Ready to bill",
    }


class Role:
    AGENCY = "AGENCY"
    CODER = "CODER"
    QA = "QA"
    MANAGER = "MANAGER"
    AI = "AI"
    SYSTEM = "SYSTEM"
    SWITCHABLE = [AGENCY, CODER, QA, MANAGER]
    LABEL = {AGENCY: "Agency", CODER: "Coder", QA: "QA", MANAGER: "Manager", AI: "AI", SYSTEM: "System"}


VISIT_TYPES = ["SOC", "ROC", "Recert", "SCIC"]

HOLD_REASONS = [
    ("PHYSICIAN_NOTE_MISSING", "Physician note missing"),
    ("DOCUMENT_UNREADABLE", "Document unreadable"),
    ("PRIMARY_DX_MISSING", "Primary diagnosis missing"),
    ("HOME_CARE_NOT_RECOMMENDED", "Home-based care not recommended"),
    ("F2F_NOT_SIGNED", "F2F not signed / not dated"),
    ("F2F_OUT_OF_WINDOW", "F2F date outside allowed window"),
    ("NURSE_DOC_INCOMPLETE", "Nurse documentation incomplete"),
    ("PHYSICIAN_CONFIRMATION", "Physician confirmation needed"),
    ("DX_CLARIFICATION", "Diagnosis clarification"),
    ("OTHER", "Other"),
]
HOLD_REASON_LABEL = dict(HOLD_REASONS)


# ---- tables -----------------------------------------------------------------
class Meta(Base):
    __tablename__ = "meta"
    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))


class Agency(Base):
    __tablename__ = "agency"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    simulate_emr_failure: Mapped[bool] = mapped_column(Boolean, default=False)


class Branch(Base):
    __tablename__ = "branch"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    contact_phone: Mapped[str] = mapped_column(String(40), default="")


class User(Base):
    __tablename__ = "user_account"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id"))
    key: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    agency: Mapped[Agency] = relationship()


class Patient(Base):
    __tablename__ = "patient"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    dob: Mapped[date | None] = mapped_column(Date, nullable=True)
    mrn: Mapped[str] = mapped_column(String(40), default="")


class Visit(Base):
    __tablename__ = "visit"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id", ondelete="CASCADE"), index=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patient.id", ondelete="CASCADE"))
    visit_type: Mapped[str] = mapped_column(String(10), default="SOC")
    soc_date: Mapped[date] = mapped_column(Date)
    physician_name: Mapped[str] = mapped_column(String(120), default="")
    nurse_name: Mapped[str] = mapped_column(String(120), default="")
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branch.id", ondelete="SET NULL"), nullable=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)   # nurse notes submitted
    coded_by: Mapped[str] = mapped_column(String(120), default="")
    qa_by: Mapped[str] = mapped_column(String(120), default="")
    nurse_visit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    nurse_notes_draft: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default=Status.AWAITING_NURSE_NOTES, index=True)
    round: Mapped[int] = mapped_column(Integer, default=0)       # AI processing round
    recode: Mapped[bool] = mapped_column(Boolean, default=False)
    check_manually: Mapped[bool] = mapped_column(Boolean, default=False)
    code_manually: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)     # optimistic lock (R-STATE-04)
    seed_key: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    patient: Mapped[Patient] = relationship()
    branch: Mapped[Branch | None] = relationship()


class Document(Base):
    __tablename__ = "document"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id", ondelete="CASCADE"), index=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))      # physician / nurse_note / hold_response
    source: Mapped[str] = mapped_column(String(10))    # upload / paste / typed
    title: Mapped[str] = mapped_column(String(200), default="")
    filename: Mapped[str] = mapped_column(String(200), default="")
    mime: Mapped[str] = mapped_column(String(60), default="text/plain")
    data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    text: Mapped[str] = mapped_column(Text, default="")
    hold_id: Mapped[int | None] = mapped_column(ForeignKey("hold.id", ondelete="SET NULL"), nullable=True)
    uploaded_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AIRun(Base):
    __tablename__ = "ai_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    round: Mapped[int] = mapped_column(Integer)
    step: Mapped[int] = mapped_column(Integer)          # 2 or 3
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(60), default="")
    status: Mapped[str] = mapped_column(String(10))     # ok / error
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    output: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CheckResult(Base):
    __tablename__ = "check_result"
    id: Mapped[int] = mapped_column(primary_key=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    round: Mapped[int] = mapped_column(Integer)
    check_code: Mapped[str] = mapped_column(String(5))
    name: Mapped[str] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(5))     # pass / warn / stop
    message: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[str] = mapped_column(Text, default="")
    document: Mapped[str] = mapped_column(String(200), default="")   # title of the document the quote came from


class CodeSet(Base):
    __tablename__ = "code_set"
    id: Mapped[int] = mapped_column(primary_key=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    round: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(10))     # AI / CODER / QA
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    lines: Mapped[list["CodeLine"]] = relationship(order_by="CodeLine.position", cascade="all, delete-orphan")


class CodeLine(Base):
    __tablename__ = "code_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    code_set_id: Mapped[int] = mapped_column(ForeignKey("code_set.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    icd10: Mapped[str] = mapped_column(String(10))      # dotted
    description: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)   # [{source, quote}]
    note: Mapped[str] = mapped_column(Text, default="")
    qa_comment: Mapped[str] = mapped_column(Text, default="")
    symptom_rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rating_quote: Mapped[str] = mapped_column(Text, default="")


class CodeFlag(Base):
    __tablename__ = "code_flag"
    id: Mapped[int] = mapped_column(primary_key=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    round: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(30))       # nurse_only / invalid_ai_code / no_nurse_evidence
    text: Mapped[str] = mapped_column(Text)
    quote: Mapped[str] = mapped_column(Text, default="")
    code: Mapped[str] = mapped_column(String(10), default="")


class Hold(Base):
    __tablename__ = "hold"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id", ondelete="CASCADE"), index=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(10))     # AI / CODER
    status: Mapped[str] = mapped_column(String(10), default="open")
    created_by: Mapped[str] = mapped_column(String(120), default="")
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_by: Mapped[str] = mapped_column(String(120), default="")
    resolution_note: Mapped[str] = mapped_column(Text, default="")
    items: Mapped[list["HoldItem"]] = relationship(order_by="HoldItem.id", cascade="all, delete-orphan")


class HoldItem(Base):
    __tablename__ = "hold_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    hold_id: Mapped[int] = mapped_column(ForeignKey("hold.id", ondelete="CASCADE"), index=True)
    reason: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text)
    code_ref: Mapped[str] = mapped_column(String(120), default="")


class QAReview(Base):
    __tablename__ = "qa_review"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id", ondelete="CASCADE"), index=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    coder_name: Mapped[str] = mapped_column(String(120), default="")
    reviewer: Mapped[str] = mapped_column(String(120), default="")
    primary_errors: Mapped[int] = mapped_column(Integer, default=0)
    secondary_errors: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[int] = mapped_column(Integer, default=100)
    feedback: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EMRWrite(Base):
    __tablename__ = "emr_write"
    id: Mapped[int] = mapped_column(primary_key=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))     # ok / error
    error: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Event(Base):
    __tablename__ = "event"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id", ondelete="CASCADE"), index=True)
    visit_id: Mapped[int | None] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), nullable=True, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="")   # user name or "AI"/"System"
    actor_role: Mapped[str] = mapped_column(String(10))
    type: Mapped[str] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    clock: Mapped[str] = mapped_column(String(10), default="")    # start/pause/resume/stop/""


class Job(Base):
    __tablename__ = "job"
    id: Mapped[int] = mapped_column(primary_key=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id", ondelete="CASCADE"), index=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visit.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))       # ai_process / emr_write
    status: Mapped[str] = mapped_column(String(10), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
