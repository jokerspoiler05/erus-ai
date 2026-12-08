import os, uuid
from pathlib import Path
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from sqlalchemy import select
from app.config import UPLOAD_DIR, ERUS_APP_NAME, ERUS_VERSION, ERUS_MAGIC_HOUR_API_KEY, ERUS_REPLICATE_TOKEN, ERUS_FAL_KEY, BLOB_READ_WRITE_TOKEN
from app.database import get_session_factory, backend_name
from app.models import Job
from app.schemas import JobOut, HealthOut
from app import engines

router = APIRouter(prefix="/api/erus")
_session = None
def _db():
    global _session
    if _session is None:
        _session = get_session_factory()
    return _session()

async def _save_upload(file: UploadFile, prefix: str) -> Path:
    ext = os.path.splitext(file.filename or "")[1] or ".bin"
    path = UPLOAD_DIR / f"{prefix}_{uuid.uuid4().hex}{ext}"
    with open(path, "wb") as f:
        while chunk := await file.read(1024 * 1024):
            f.write(chunk)
    return path

@router.get("/health", response_model=HealthOut)
async def health():
    storage = "vercel_blob" if BLOB_READ_WRITE_TOKEN else "local"
    return HealthOut(app=ERUS_APP_NAME, version=ERUS_VERSION, status="online", backend=backend_name(), storage=storage, engines={"magic_hour": bool(ERUS_MAGIC_HOUR_API_KEY), "replicate": bool(ERUS_REPLICATE_TOKEN), "fal": bool(ERUS_FAL_KEY)})

@router.get("/about")
async def about():
    return {"name": ERUS_APP_NAME, "tagline": "Turn any video into anime. Create any cartoon character. Animate any photo.", "version": ERUS_VERSION, "features": ["Video-to-Anime", "Text-to-Character-Video", "Photo-to-Video"]}

@router.post("/video-to-anime")
async def video_to_anime(video: UploadFile = File(...), style: str = Form("Anime")):
    path = await _save_upload(video, "v2a")
    async with _db() as db:
        job = Job(kind="video", engine="magic_hour", status="queued", style=style)
        db.add(job); await db.commit(); await db.refresh(job)
        jid = job.id
    try:
        ext = await engines.magic_hour_submit(path, style)
        async with _db() as db:
            j = await db.get(Job, jid); j.external_id, j.status = ext, "processing"; await db.commit()
    except Exception as e:
        async with _db() as db:
            j = await db.get(Job, jid); j.status, j.error = "failed", str(e); await db.commit()
        raise HTTPException(500, str(e))
    return {"job_id": jid, "status": "processing"}

@router.post("/text-to-character")
async def text_to_character(prompt: str = Form(...), style: str = Form("Anime")):
    async with _db() as db:
        job = Job(kind="text", engine="replicate", status="queued", style=style, prompt=prompt)
        db.add(job); await db.commit(); await db.refresh(job)
        jid = job.id
    try:
        ext = await engines.replicate_submit(prompt, style)
        async with _db() as db:
            j = await db.get(Job, jid); j.external_id, j.status = ext, "processing"; await db.commit()
    except Exception as e:
        async with _db() as db:
            j = await db.get(Job, jid); j.status, j.error = "failed", str(e); await db.commit()
        raise HTTPException(500, str(e))
    return {"job_id": jid, "status": "processing"}

@router.post("/photo-to-video")
async def photo_to_video(photo: UploadFile = File(...), motion: str = Form("gentle smile, hair swaying, cinematic camera push-in")):
    path = await _save_upload(photo, "p2v")
    async with _db() as db:
        job = Job(kind="photo", engine="fal", status="queued", prompt=motion)
        db.add(job); await db.commit(); await db.refresh(job)
        jid = job.id
    try:
        ext = await engines.fal_submit(path, motion)
        async with _db() as db:
            j = await db.get(Job, jid); j.external_id, j.status = ext, "processing"; await db.commit()
    except Exception as e:
        async with _db() as db:
            j = await db.get(Job, jid); j.status, j.error = "failed", str(e); await db.commit()
        raise HTTPException(500, str(e))
    return {"job_id": jid, "status": "processing"}

@router.get("/jobs/{job_id}", response_model=JobOut)
async def get_job(job_id: str):
    async with _db() as db:
        job = await db.get(Job, job_id)
        if not job: raise HTTPException(404, "Job not found")
        return job

@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(limit: int = 30):
    async with _db() as db:
        rows = (await db.execute(select(Job).order_by(Job.created_at.desc()).limit(limit))).scalars().all()
        return rows
