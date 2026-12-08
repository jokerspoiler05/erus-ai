import uuid
import httpx
import base64
import tempfile
import os
from pathlib import Path
from vercel_blob import put

from app.config import (
    ERUS_MAGIC_HOUR_API_KEY, ERUS_REPLICATE_TOKEN, ERUS_FAL_KEY,
    MAGIC_HOUR_BASE, REPLICATE_BASE, FAL_BASE, BLOB_READ_WRITE_TOKEN
)

STYLE_MAP = {
    "Anime": "Japanese anime style, cel shading, bold outlines, vibrant colors",
    "3D Cartoon": "Pixar-style 3D cartoon, soft lighting, expressive faces",
    "Comic Book": "American comic book style, halftone dots, strong ink lines",
    "Cyberpunk": "Cyberpunk anime, neon lights, rain, blade-runner aesthetic",
    "Claymation": "Stop-motion claymation, soft handmade texture",
    "Flat Pastel": "Flat cel shading, warm pastel tones, clean ink outlines",
    "Chibi": "chibi anime character, big eyes, cute",
}

async def _download_and_upload(url: str, prefix: str) -> str:
    """Downloads video, uploads to Vercel Blob, returns public URL."""
    async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:
        async with client.stream("GET", url) as r:
            r.raise_for_status()
            
            # Write to a temporary file first
            fd, temp_path = tempfile.mkstemp(suffix=".mp4")
            os.close(fd)
            try:
                with open(temp_path, "wb") as f:
                    async for chunk in r.aiter_bytes():
                        f.write(chunk)
                
                # Upload to Vercel Blob
                if BLOB_READ_WRITE_TOKEN:
                    with open(temp_path, "rb") as f:
                        blob_res = put(
                            f"erus_{prefix}_{uuid.uuid4().hex}.mp4",
                            f.read(),
                            {"access": "public", "token": BLOB_READ_WRITE_TOKEN}
                        )
                    return blob_res["url"]
                else:
                    # Local fallback
                    return f"/media/{os.path.basename(temp_path)}"
            finally:
                if os.path.exists(temp_path):
                    os.remove(temp_path)

# ---------- Magic Hour ----------
async def magic_hour_submit(video_path: Path, style: str) -> str:
    if not ERUS_MAGIC_HOUR_API_KEY:
        raise RuntimeError("MAGIC_HOUR key missing")
    prompt = STYLE_MAP.get(style, style)
    with open(video_path, "rb") as f:
        data = f.read()

    async with httpx.AsyncClient(timeout=120) as client:
        init = await client.post(f"{MAGIC_HOUR_BASE}/files/upload-urls", headers={"Authorization": f"Bearer {ERUS_MAGIC_HOUR_API_KEY}"}, json={"items": [{"type": "video", "extension": "mp4"}]})
        init.raise_for_status()
        item = init.json()["items"][0]
        
        await client.put(item["upload_url"], content=data, headers={"Content-Type": "video/mp4"})
        
        job = await client.post(f"{MAGIC_HOUR_BASE}/video-to-video", headers={"Authorization": f"Bearer {ERUS_MAGIC_HOUR_API_KEY}"}, json={"assets": {"video_file_path": f"api-assets/{item['id']}"}, "style": {"prompt": prompt}, "name": f"erus-{uuid.uuid4().hex[:8]}"})
        job.raise_for_status()
        return job.json()["id"]

async def magic_hour_poll(external_id: str) -> tuple[str, str | None]:
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.get(f"{MAGIC_HOUR_BASE}/video-projects/{external_id}", headers={"Authorization": f"Bearer {ERUS_MAGIC_HOUR_API_KEY}"})
        r.raise_for_status()
        data = r.json()
        if data.get("status") == "complete":
            return "done", await _download_and_upload(data["downloads"][0]["url"], "v2a")
        if data.get("status") == "error":
            return "failed", None
        return "processing", None

# ---------- Replicate ----------
async def replicate_submit(prompt: str, style: str) -> str:
    if not ERUS_REPLICATE_TOKEN:
        raise RuntimeError("REPLICATE token missing")
    full = f"{STYLE_MAP.get(style, '')} {prompt}".strip()
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(f"{REPLICATE_BASE}/predictions", headers={"Authorization": f"Token {ERUS_REPLICATE_TOKEN}", "Content-Type": "application/json"}, json={"version": "minimax/video-01", "input": {"prompt": full}})
        r.raise_for_status()
        return r.json()["id"]

async def replicate_poll(external_id: str) -> tuple[str, str | None]:
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.get(f"{REPLICATE_BASE}/predictions/{external_id}", headers={"Authorization": f"Token {ERUS_REPLICATE_TOKEN}"})
        r.raise_for_status()
        data = r.json()
        if data["status"] == "succeeded":
            out = data["output"]
            url = out if isinstance(out, str) else out[0]
            return "done", await _download_and_upload(url, "t2c")
        if data["status"] == "failed":
            return "failed", None
        return "processing", None

# ---------- fal.ai ----------
async def fal_submit(photo_path: Path, motion: str) -> str:
    if not ERUS_FAL_KEY:
        raise RuntimeError("FAL key missing")
    with open(photo_path, "rb") as f:
        raw = f.read()
    data_uri = f"data:image/jpeg;base64,{base64.b64encode(raw).decode()}"

    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(f"{FAL_BASE}/fal-ai/kling-video/v1.6/standard/image-to-video", headers={"Authorization": f"Key {ERUS_FAL_KEY}"}, json={"image_url": data_uri, "prompt": motion, "duration": "5"})
        r.raise_for_status()
        return r.json()["request_id"]

async def fal_poll(external_id: str) -> tuple[str, str | None]:
    async with httpx.AsyncClient(timeout=60) as client:
        s = await client.get(f"{FAL_BASE}/fal-ai/kling-video/requests/{external_id}/status", headers={"Authorization": f"Key {ERUS_FAL_KEY}"})
        s.raise_for_status()
        st = s.json()
        if st["status"] == "COMPLETED":
            res = await client.get(f"{FAL_BASE}/fal-ai/kling-video/requests/{external_id}", headers={"Authorization": f"Key {ERUS_FAL_KEY}"})
            res.raise_for_status()
            return "done", await _download_and_upload(res.json()["video"]["url"], "p2v")
        if st["status"] in ("FAILED", "ERROR"):
            return "failed", None
        return "processing", None
