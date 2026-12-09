import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite drops tzinfo, so store naive UTC everywhere)."""
    return datetime.now(UTC).replace(tzinfo=None)


def _uuid() -> str:
    return uuid.uuid4().hex


class JobStatus:
    QUEUED = "queued"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"

    ACTIVE = (QUEUED, PROCESSING)
    FINAL = (DONE, FAILED)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_owner_created", "owner", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    engine: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=JobStatus.QUEUED, index=True)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Provider-supplied polling URLs (fal.ai), so we never rebuild them by hand.
    status_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Shown to the client. Internal provider detail goes to the logs, not here.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A source file we hold in Blob storage for this job; deleted once the job ends.
    input_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    style: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    polled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
