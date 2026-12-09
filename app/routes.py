from __future__ import annotations

import logging
import mimetypes
import re
from datetime import timedelta
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import config, engines
from app.auth import require_api_key
from app.database import DatabaseNotConfigured, backend_name, get_session
from app.jobs import refresh_job
from app.models import Job, JobStatus, utcnow
from app.schemas import ErrorOut, HealthOut, JobCreated, JobOut
from app.storage import UPLOAD_PREFIX, StorageError, delete_blob, generate_client_token, is_own_upload, storage_backend

log = logging.getLogger("erus.routes")

router = APIRouter(prefix="/api/erus")

VIDEO_TYPES = {"mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm", "m4v": "video/x-m4v"}
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
FAL_DURATIONS = ("5", "10")

ERRORS = {
    401: {"model": ErrorOut, "description": "Missing or invalid API key"},
    413: {"model": ErrorOut, "description": "Upload too large"},
    429: {"model": ErrorOut, "description": "Daily job limit reached"},
    502: {"model": ErrorOut, "description": "The AI provider rejected or failed the request"},
    503: {"model": ErrorOut, "description": "Engine or server not configured"},
}


# ---------------------------------------------------------------- helpers
def _https_url(url: str, field: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise HTTPException(422, f"{field} must be a public https URL")
    return url.strip()


def _validate_style(style: str) -> str:
    if style not in engines.STYLES:
        raise HTTPException(422, f"Unknown style. Choose one of: {', '.join(engines.STYLES)}")
    return style


def _validate_text(value: str, field: str) -> str:
    value = value.strip()
    if not value:
        raise HTTPException(422, f"{field} must not be empty")
    if len(value) > config.settings.max_prompt_chars:
        raise HTTPException(422, f"{field} is longer than {config.settings.max_prompt_chars} characters")
    return value


async def _read_limited(upload: UploadFile) -> bytes:
    limit = config.settings.max_upload_bytes
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            413,
            f"File is larger than {config.settings.max_upload_mb:g} MB; upload it to storage and pass its URL instead",
        )
    if not data:
        raise HTTPException(422, "Uploaded file is empty")
    return data


def _require_engine(name: str) -> None:
    if not engines.configured_engines().get(name):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "This feature is not available right now")


async def _check_quota(db: AsyncSession, owner: str) -> None:
    limit = config.settings.daily_job_limit
    if limit <= 0:
        return
    since = utcnow() - timedelta(days=1)
    count = await db.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.owner == owner, Job.created_at >= since)
        # Jobs we never managed to hand to a provider cost nothing; don't count them.
        .where((Job.external_id.is_not(None)) | (Job.status != JobStatus.FAILED))
    )
    if count >= limit:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, f"Daily limit of {limit} jobs reached")


async def _start_job(db: AsyncSession, job: Job, submit) -> JobCreated:
    """Insert the job, hand it to the provider, and record the outcome."""
    db.add(job)
    await db.commit()
    try:
        sub: engines.Submission = await submit()
    except engines.EngineNotConfigured:
        job.status, job.error = JobStatus.FAILED, "Engine not configured"
        await db.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "This feature is not available right now") from None
    except Exception:
        log.exception("submission failed for job %s (%s)", job.id, job.engine)
        job.status, job.error = JobStatus.FAILED, "The AI provider rejected the request"
        await db.commit()
        if job.input_url:
            await delete_blob(job.input_url)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The AI provider rejected the request; please try again"
        ) from None
    job.external_id, job.status_url, job.response_url = sub.external_id, sub.status_url, sub.response_url
    job.status = JobStatus.PROCESSING
    await db.commit()
    return JobCreated(job_id=job.id, status=job.status)


# ---------------------------------------------------------------- public
@router.get("/health", response_model=HealthOut)
async def health():
    db_state = "ok"
    try:
        async for db in get_session():
            await db.execute(text("SELECT 1"))
    except DatabaseNotConfigured:
        db_state = "not_configured"
    except Exception:
        log.exception("health check: database unavailable")
        db_state = "unavailable"
    s = config.settings
    return HealthOut(
        app=s.app_name,
        version=s.version,
        status="online" if db_state == "ok" else "degraded",
        database=db_state if db_state == "not_configured" else f"{backend_name()}:{db_state}",
        storage=storage_backend(),
        engines=engines.configured_engines(),
    )


@router.get("/about")
async def about():
    s = config.settings
    return {
        "name": s.app_name,
        "tagline": "Turn any video into anime. Create any cartoon character. Animate any photo.",
        "version": s.version,
        "features": ["Video-to-Anime", "Text-to-Character-Video", "Photo-to-Video"],
        "engines": engines.configured_engines(),
        "limits": {
            "max_upload_mb": s.max_upload_mb,
            "max_video_seconds": s.max_video_seconds,
            "max_prompt_chars": s.max_prompt_chars,
            "daily_job_limit": s.daily_job_limit,
            "direct_uploads": bool(s.blob_token),
            "max_direct_video_mb": s.max_direct_video_mb,
            "max_direct_photo_mb": s.max_direct_photo_mb,
        },
    }


@router.get("/styles")
async def styles():
    return {"styles": [{"name": name, "description": s.prompt} for name, s in engines.STYLES.items()]}


# ---------------------------------------------------------------- direct uploads
_UPLOAD_PATH = re.compile(
    r"^" + re.escape(UPLOAD_PREFIX) + r"(video|photo)/[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.([a-z0-9]{2,4})$"
)
_UPLOAD_TYPES = {
    "video": {"mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm", "m4v": "video/x-m4v"},
    "photo": {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"},
}


@router.post("/uploads", responses=ERRORS)
async def upload_token(
    event: dict = Body(...),
    owner: str = Depends(require_api_key),
    db: AsyncSession = Depends(get_session),
):
    """Issue a short-lived Vercel Blob client token so the browser can upload large files directly.

    Speaks the protocol of `upload(..., { handleUploadUrl })` from `@vercel/blob/client`.
    """
    if event.get("type") != "blob.generate-client-token":
        raise HTTPException(400, "Unsupported upload event")
    if not config.settings.blob_token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Large uploads are not available right now")
    pathname = str((event.get("payload") or {}).get("pathname") or "")
    match = _UPLOAD_PATH.match(pathname)
    if not match or match.group(2) not in _UPLOAD_TYPES[match.group(1)]:
        raise HTTPException(422, "Unsupported file name or type")
    await _check_quota(db, owner)
    kind = match.group(1)
    s = config.settings
    max_mb = s.max_direct_video_mb if kind == "video" else s.max_direct_photo_mb
    try:
        token = generate_client_token(
            pathname,
            allowed_content_types=sorted(set(_UPLOAD_TYPES[kind].values())),
            maximum_size_in_bytes=int(max_mb * 1024 * 1024),
        )
    except StorageError:
        log.exception("could not create upload token")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Large uploads are not available right now") from None
    return {"type": "blob.generate-client-token", "clientToken": token}


# ---------------------------------------------------------------- jobs
@router.post("/video-to-anime", status_code=status.HTTP_202_ACCEPTED, response_model=JobCreated, responses=ERRORS)
async def video_to_anime(
    video: UploadFile | None = File(None, description="Small video file (see ERUS_MAX_UPLOAD_MB)"),
    video_url: str | None = Form(None, description="Public https URL ending in .mp4/.mov/.webm/.m4v"),
    style: str = Form("Anime"),
    start_seconds: float = Form(0.0, ge=0),
    end_seconds: float = Form(5.0, gt=0),
    owner: str = Depends(require_api_key),
    db: AsyncSession = Depends(get_session),
):
    _validate_style(style)
    if (video is None) == (not video_url):
        raise HTTPException(422, "Send either a video file or a video_url, not both")
    if end_seconds <= start_seconds:
        raise HTTPException(422, "end_seconds must be greater than start_seconds")
    if end_seconds - start_seconds > config.settings.max_video_seconds:
        raise HTTPException(
            422,
            f"Clips are limited to {config.settings.max_video_seconds:g} seconds",
        )

    if video_url:
        video_url = _https_url(video_url, "video_url")
        ext = PurePosixPath(urlsplit(video_url).path).suffix.lstrip(".").lower()
        if ext not in VIDEO_TYPES:
            raise HTTPException(422, "video_url must end in .mp4, .mov, .webm or .m4v")
        data = None
    else:
        ext = PurePosixPath(video.filename or "").suffix.lstrip(".").lower()
        if ext not in VIDEO_TYPES:
            ext = (mimetypes.guess_extension(video.content_type or "") or "").lstrip(".")
        if ext not in VIDEO_TYPES:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Video must be .mp4, .mov, .webm or .m4v")
        data = await _read_limited(video)

    _require_engine("magic_hour")
    await _check_quota(db, owner)

    async def submit():
        source = video_url or await engines.magic_hour_upload(data, ext, VIDEO_TYPES[ext])
        return await engines.magic_hour_submit(source, style, start_seconds, end_seconds)

    job = Job(
        owner=owner,
        kind="video",
        engine="magic_hour",
        style=style,
        input_url=video_url if is_own_upload(video_url) else None,
    )
    return await _start_job(db, job, submit)


@router.post("/text-to-character", status_code=status.HTTP_202_ACCEPTED, response_model=JobCreated, responses=ERRORS)
async def text_to_character(
    prompt: str = Form(...),
    style: str = Form("Anime"),
    owner: str = Depends(require_api_key),
    db: AsyncSession = Depends(get_session),
):
    _validate_style(style)
    prompt = _validate_text(prompt, "prompt")
    _require_engine("replicate")
    await _check_quota(db, owner)
    job = Job(owner=owner, kind="text", engine="replicate", style=style, prompt=prompt)
    return await _start_job(db, job, lambda: engines.replicate_submit(prompt, style))


@router.post("/photo-to-video", status_code=status.HTTP_202_ACCEPTED, response_model=JobCreated, responses=ERRORS)
async def photo_to_video(
    photo: UploadFile | None = File(None, description="JPEG, PNG or WebP image"),
    photo_url: str | None = Form(None, description="Public https URL of the image"),
    motion: str = Form("gentle smile, hair swaying, cinematic camera push-in"),
    duration: str = Form("5", description="Clip length in seconds: 5 or 10"),
    owner: str = Depends(require_api_key),
    db: AsyncSession = Depends(get_session),
):
    motion = _validate_text(motion, "motion")
    if duration not in FAL_DURATIONS:
        raise HTTPException(422, "duration must be 5 or 10")
    if (photo is None) == (not photo_url):
        raise HTTPException(422, "Send either a photo file or a photo_url, not both")

    if photo_url:
        image = _https_url(photo_url, "photo_url")
    else:
        content_type = (photo.content_type or "").lower()
        if content_type not in IMAGE_TYPES:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Photo must be JPEG, PNG or WebP")
        image = engines.image_data_uri(await _read_limited(photo), content_type)

    _require_engine("fal")
    await _check_quota(db, owner)
    job = Job(
        owner=owner,
        kind="photo",
        engine="fal",
        prompt=motion,
        input_url=photo_url if is_own_upload(photo_url) else None,
    )
    return await _start_job(db, job, lambda: engines.fal_submit(image, motion, duration))


@router.get("/jobs/{job_id}", response_model=JobOut, responses={404: {"model": ErrorOut}, **ERRORS})
async def get_job(job_id: str, owner: str = Depends(require_api_key), db: AsyncSession = Depends(get_session)):
    job = await db.get(Job, job_id)
    if job is None or job.owner != owner:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return await refresh_job(db, job)


@router.get("/jobs", response_model=list[JobOut], responses=ERRORS)
async def list_jobs(
    limit: int = Query(30, ge=1, le=100),
    owner: str = Depends(require_api_key),
    db: AsyncSession = Depends(get_session),
):
    rows = await db.scalars(select(Job).where(Job.owner == owner).order_by(Job.created_at.desc()).limit(limit))
    return list(rows)
