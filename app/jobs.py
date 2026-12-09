"""Job lifecycle: bringing a job up to date with its provider.

There is no background worker: serverless platforms freeze the process between
requests. Instead a job is refreshed when a client asks for it, at most once per
ERUS_POLL_MIN_INTERVAL_SECONDS, and failed once it exceeds ERUS_JOB_TIMEOUT_SECONDS.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app import config, engines
from app.models import Job, JobStatus, utcnow
from app.storage import delete_blob, persist_result

log = logging.getLogger("erus.jobs")

RESULT_COPY_LEASE_SECONDS = 180


async def _poll(job: Job) -> engines.PollResult:
    if job.engine == "magic_hour":
        return await engines.magic_hour_poll(job.external_id)
    if job.engine == "replicate":
        return await engines.replicate_poll(job.external_id)
    if job.engine == "fal":
        return await engines.fal_poll(job.external_id, job.status_url, job.response_url)
    return engines.PollResult("failed", error="Unknown engine")


async def _claim(db: AsyncSession, job: Job) -> bool:
    """Atomically take the right to poll this job now (guards against concurrent clients)."""
    settings = config.settings
    now = utcnow()
    threshold = now - timedelta(seconds=settings.poll_min_interval_seconds)
    stmt = (
        update(Job)
        .where(Job.id == job.id, Job.status.in_(JobStatus.ACTIVE))
        .where((Job.polled_at.is_(None)) | (Job.polled_at <= threshold))
        .values(polled_at=now)
    )
    result = await db.execute(stmt)
    await db.commit()
    return result.rowcount == 1


async def refresh_job(db: AsyncSession, job: Job) -> Job:
    if job.status not in JobStatus.ACTIVE or not job.external_id:
        return job

    settings = config.settings
    if utcnow() - job.created_at > timedelta(seconds=settings.job_timeout_seconds):
        job.status, job.error, job.completed_at = JobStatus.FAILED, "Timed out", utcnow()
        await db.commit()
        await _cleanup_input(db, job)
        return job

    if not await _claim(db, job):
        await db.refresh(job)
        return job

    try:
        result = await _poll(job)
    except engines.EngineNotConfigured:
        log.error("engine %s not configured while polling job %s", job.engine, job.id)
        await db.refresh(job)
        return job
    except Exception:
        # Transient provider/network trouble: keep the job active and try again next time.
        log.exception("poll failed for job %s", job.id)
        await db.refresh(job)
        return job

    if result.status == "done":
        # Copying the result can take a while; hold the claim so concurrent
        # requests don't copy it a second time.
        job.polled_at = utcnow() + timedelta(seconds=RESULT_COPY_LEASE_SECONDS)
        await db.commit()
        job.result_url = await persist_result(result.url, job.kind)
        job.status, job.error, job.completed_at = JobStatus.DONE, None, utcnow()
    elif result.status == "failed":
        job.status, job.error, job.completed_at = JobStatus.FAILED, result.error, utcnow()
    else:
        job.status = JobStatus.PROCESSING
    await db.commit()
    if job.status in JobStatus.FINAL:
        await _cleanup_input(db, job)
    return job


async def _cleanup_input(db: AsyncSession, job: Job) -> None:
    if job.input_url:
        await delete_blob(job.input_url)
        job.input_url = None
        await db.commit()
