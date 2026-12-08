import asyncio
import logging
from sqlalchemy import select
from app.database import get_session_factory
from app.models import Job
from app import engines

log = logging.getLogger("erus.worker")
POLL_INTERVAL = 5
MAX_AGE_SECONDS = 60 * 20

_session_factory = None
def _session():
    global _session_factory
    if _session_factory is None:
        _session_factory = get_session_factory()
    return _session_factory()

async def _process_job(job_id: str) -> None:
    elapsed = 0
    while elapsed < MAX_AGE_SECONDS:
        await asyncio.sleep(POLL_INTERVAL)
        elapsed += POLL_INTERVAL

        async with _session() as db:
            job = await db.get(Job, job_id)
            if not job or job.status in ("done", "failed"):
                return
            try:
                if job.engine == "magic_hour":
                    status, url = await engines.magic_hour_poll(job.external_id)
                elif job.engine == "replicate":
                    status, url = await engines.replicate_poll(job.external_id)
                elif job.engine == "fal":
                    status, url = await engines.fal_poll(job.external_id)
                else:
                    job.status, job.error = "failed", f"Unknown engine {job.engine}"
                    await db.commit()
                    return

                if status == "done":
                    job.status, job.result_url = "done", url
                elif status == "failed":
                    job.status, job.error = "failed", "Engine reported failure"
                await db.commit()

                if job.status in ("done", "failed"):
                    return
            except Exception as e:
                log.exception("poll error job=%s", job_id)
                job.error = str(e)
                await db.commit()

    async with _session() as db:
        job = await db.get(Job, job_id)
        if job and job.status not in ("done", "failed"):
            job.status, job.error = "failed", "Timed out"
            await db.commit()

async def worker_loop():
    watching: set[str] = set()
    log.info("Worker started")
    while True:
        try:
            async with _session() as db:
                rows = (await db.execute(select(Job.id).where(Job.status.in_(("queued", "processing"))))).scalars().all()
            for jid in rows:
                if jid not in watching:
                    watching.add(jid)
                    asyncio.create_task(_watch(jid, watching))
        except Exception:
            log.exception("worker loop error")
        await asyncio.sleep(POLL_INTERVAL)

async def _watch(job_id: str, watching: set[str]) -> None:
    try:
        await _process_job(job_id)
    finally:
        watching.discard(job_id)
