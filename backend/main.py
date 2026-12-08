import os
import uuid
import asyncio
import base64
import httpx
import aiofiles
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from config import (
    ERUS_APP_NAME, ERUS_VERSION,
    ERUS_MAGIC_HOUR_API_KEY, ERUS_REPLICATE_TOKEN, ERUS_FAL_KEY,
    MAGIC_HOUR_BASE, REPLICATE_BASE, UPLOAD_DIR, OUTPUT_DIR
)

app = FastAPI(
    title=f"{ERUS_APP_NAME} API",
    description="Turn any video into anime, generate cartoon characters, and animate photos.",
    version=ERUS_VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/erus-outputs", StaticFiles(directory=OUTPUT_DIR), name="erus-outputs")


# ---------- Erus AI Helpers ----------
async def erus_save_upload(file: UploadFile) -> str:
    ext = os.path.splitext(file.filename)[1] or ".bin"
    path = os.path.join(UPLOAD_DIR, f"erus_{uuid.uuid4().hex}{ext}")
    async with aiofiles.open(path, "wb") as f:
        await f.write(await file.read())
    return path


async def erus_download(url: str, prefix: str) -> str:
    out = os.path.join(OUTPUT_DIR, f"erus_{prefix}_{uuid.uuid4().hex}.mp4")
    async with httpx.AsyncClient(timeout=300) as client:
        async with client.stream("GET", url) as r:
            r.raise_for_status()
            async with aiofiles.open(out, "wb") as f:
                async for chunk in r.aiter_bytes():
                    await f.write(chunk)
    return f"/erus-outputs/{os.path.basename(out)}"


# ---------- Erus AI: Video → Anime ----------
@app.post("/api/erus/video-to-anime")
async def erus_video_to_anime(
    video: UploadFile = File(...),
    style: str = Form("Anime"),
):
    if not ERUS_MAGIC_HOUR_API_KEY:
        raise HTTPException(500, "Erus AI: MAGIC_HOUR key missing")

    input_path = await erus_save_upload(video)

    async with httpx.AsyncClient(timeout=60) as client:
        init = await client.post(
            f"{MAGIC_HOUR_BASE}/files/upload-urls",
            headers={"Authorization": f"Bearer {ERUS_MAGIC_HOUR_API_KEY}"},
            json={"items": [{"type": "video", "extension": "mp4"}]},
        )
        init.raise_for_status()
        item = init.json()["items"][0]
        upload_url, file_asset_id = item["upload_url"], item["id"]

        async with aiofiles.open(input_path, "rb") as f:
            data = await f.read()
        put = await client.put(upload_url, content=data,
                               headers={"Content-Type": "video/mp4"})
        put.raise_for_status()

        erus_style_map = {
            "Anime": "Japanese anime style, cel shading, bold outlines, vibrant colors",
            "3D Cartoon": "Pixar-style 3D cartoon, soft lighting, expressive faces",
            "Comic Book": "American comic book style, halftone dots, strong ink lines",
            "Cyberpunk": "Cyberpunk anime, neon lights, rain, blade-runner aesthetic",
            "Claymation": "Stop-motion claymation, soft handmade texture",
            "Flat Pastel": "Flat cel shading, warm pastel tones, clean ink outlines",
        }

        job = await client.post(
            f"{MAGIC_HOUR_BASE}/video-to-video",
            headers={"Authorization": f"Bearer {ERUS_MAGIC_HOUR_API_KEY}"},
            json={
                "assets": {"video_file_path": f"api-assets/{file_asset_id}"},
                "style": {"prompt": erus_style_map.get(style, style)},
                "name": f"erus-{uuid.uuid4().hex[:8]}",
            },
        )
        job.raise_for_status()
        job_id = job.json()["id"]

    result_url = await erus_poll_magic_hour(job_id)
    return {"engine": ERUS_APP_NAME, "status": "done", "video_url": result_url}


async def erus_poll_magic_hour(job_id: str, max_wait=600, interval=10) -> str:
    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(max_wait // interval):
            await asyncio.sleep(interval)
            r = await client.get(
                f"{MAGIC_HOUR_BASE}/video-projects/{job_id}",
                headers={"Authorization": f"Bearer {ERUS_MAGIC_HOUR_API_KEY}"},
            )
            r.raise_for_status()
            data = r.json()
            if data.get("status") == "complete":
                return await erus_download(data["downloads"][0]["url"], "v2a")
            if data.get("status") == "error":
                raise HTTPException(500, f"Erus AI render failed: {data}")
    raise HTTPException(504, "Erus AI: render timeout")


# ---------- Erus AI: Text → Character Video ----------
@app.post("/api/erus/text-to-character")
async def erus_text_to_character(
    prompt: str = Form(...),
    style: str = Form("Anime"),
):
    if not ERUS_REPLICATE_TOKEN:
        raise HTTPException(500, "Erus AI: REPLICATE token missing")

    erus_prefix = {
        "Anime": "anime character, cel-shaded, studio quality, ",
        "3D Cartoon": "Pixar 3D character, soft global illumination, ",
        "Comic Book": "comic book character, bold ink, halftone, ",
        "Chibi": "chibi anime character, big eyes, cute, ",
    }.get(style, "")

    full_prompt = erus_prefix + prompt

    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            f"{REPLICATE_BASE}/predictions",
            headers={
                "Authorization": f"Token {ERUS_REPLICATE_TOKEN}",
                "Content-Type": "application/json",
            },
            json={
                "version": "minimax/video-01",
                "input": {"prompt": full_prompt},
            },
        )
        r.raise_for_status()
        pred = r.json()
        poll_url = pred["urls"]["get"]

        for _ in range(120):
            await asyncio.sleep(5)
            p = await client.get(
                poll_url,
                headers={"Authorization": f"Token {ERUS_REPLICATE_TOKEN}"},
            )
            p.raise_for_status()
            data = p.json()
            if data["status"] == "succeeded":
                video_url = data["output"] if isinstance(data["output"], str) \
                            else data["output"][0]
                local = await erus_download(video_url, "t2c")
                return {"engine": ERUS_APP_NAME, "status": "done", "video_url": local}
            if data["status"] == "failed":
                raise HTTPException(500, data.get("error", "Erus AI: failed"))
    raise HTTPException(504, "Erus AI: timeout")


# ---------- Erus AI: Photo → Video ----------
@app.post("/api/erus/photo-to-video")
async def erus_photo_to_video(
    photo: UploadFile = File(...),
    motion: str = Form("gentle smile, hair swaying, cinematic camera push-in"),
):
    if not ERUS_FAL_KEY:
        raise HTTPException(500, "Erus AI: FAL key missing")

    photo_path = await erus_save_upload(photo)
    async with aiofiles.open(photo_path, "rb") as f:
        raw = await f.read()
    data_uri = f"data:image/jpeg;base64,{base64.b64encode(raw).decode()}"

    async with httpx.AsyncClient(timeout=600) as client:
        r = await client.post(
            "https://queue.fal.run/fal-ai/kling-video/v1.6/standard/image-to-video",
            headers={"Authorization": f"Key {ERUS_FAL_KEY}"},
            json={"image_url": data_uri, "prompt": motion, "duration": "5"},
        )
        r.raise_for_status()
        job = r.json()

        for _ in range(120):
            await asyncio.sleep(5)
            s = await client.get(
                job["status_url"],
                headers={"Authorization": f"Key {ERUS_FAL_KEY}"},
            )
            s.raise_for_status()
            st = s.json()
            if st["status"] == "COMPLETED":
                res = await client.get(
                    job["response_url"],
                    headers={"Authorization": f"Key {ERUS_FAL_KEY}"},
                )
                res.raise_for_status()
                local = await erus_download(res.json()["video"]["url"], "p2v")
                return {"engine": ERUS_APP_NAME, "status": "done", "video_url": local}
            if st["status"] in ("FAILED", "ERROR"):
                raise HTTPException(500, st)
    raise HTTPException(504, "Erus AI: timeout")


# ---------- Erus AI: Health ----------
@app.get("/api/erus/health")
def erus_health():
    return {
        "app": ERUS_APP_NAME,
        "version": ERUS_VERSION,
        "status": "online",
        "engines": {
            "magic_hour": bool(ERUS_MAGIC_HOUR_API_KEY),
            "replicate": bool(ERUS_REPLICATE_TOKEN),
            "fal": bool(ERUS_FAL_KEY),
        },
    }


@app.get("/api/erus/about")
def erus_about():
    return {
        "name": ERUS_APP_NAME,
        "tagline": "Turn any video into anime. Create any cartoon character. Animate any photo.",
        "version": ERUS_VERSION,
        "features": [
            "Video-to-Anime",
            "Text-to-Character-Video",
            "Photo-to-Video",
        ],
    }