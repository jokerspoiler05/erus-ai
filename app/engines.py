"""Clients for the three AI video providers.

Request and response shapes were checked against each provider's official SDK:
magic-hour 0.107, replicate 1.0.7, fal-client 1.1.
"""

from __future__ import annotations

import base64
import logging
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app import config

log = logging.getLogger("erus.engines")

TIMEOUT = httpx.Timeout(60, connect=15)
UPLOAD_TIMEOUT = httpx.Timeout(120, connect=15)


@dataclass(frozen=True)
class Style:
    magic_hour_art_style: str  # one of Magic Hour's `style.art_style` values
    prompt: str


STYLES: dict[str, Style] = {
    "Anime": Style("Sharp Anime", "Japanese anime style, cel shading, bold outlines, vibrant colors"),
    "Soft Anime": Style("Soft Anime", "Soft anime style, gentle shading, warm light"),
    "3D Cartoon": Style("3D Render", "3D animated cartoon, soft lighting, expressive faces"),
    "Comic Book": Style("Comic", "American comic book style, halftone dots, strong ink lines"),
    "Cyberpunk": Style("Cyberpunk", "Cyberpunk anime, neon lights, rain, futuristic city"),
    "Claymation": Style("Claymation", "Stop-motion claymation, soft handmade texture"),
    "Flat Pastel": Style("Illustration", "Flat cel shading, warm pastel tones, clean ink outlines"),
    "Chibi": Style("Chibi", "Chibi anime character, big eyes, cute proportions"),
    "Watercolor": Style("Watercolor", "Watercolor painting, soft washes, paper texture"),
}


class EngineNotConfigured(RuntimeError):
    """The provider's API key is not set."""


class ProviderError(RuntimeError):
    """A provider call failed. `str(err)` is internal detail for logs only."""


@dataclass(frozen=True)
class Submission:
    external_id: str
    status_url: str | None = None
    response_url: str | None = None


@dataclass(frozen=True)
class PollResult:
    status: str  # "processing" | "done" | "failed"
    url: str | None = None
    error: str | None = None  # safe to show to the client


def _raise_for(resp: httpx.Response, what: str) -> None:
    if resp.status_code >= 400:
        raise ProviderError(f"{what}: HTTP {resp.status_code} {resp.text[:500]}")


# ---------------------------------------------------------------- Magic Hour
def _mh_headers() -> dict[str, str]:
    key = config.settings.magic_hour_api_key
    if not key:
        raise EngineNotConfigured("magic_hour")
    return {"Authorization": f"Bearer {key}"}


async def magic_hour_upload(data: bytes, extension: str, content_type: str) -> str:
    """Upload a video to Magic Hour's storage and return its `file_path`."""
    base = config.settings.magic_hour_base
    async with httpx.AsyncClient(timeout=UPLOAD_TIMEOUT) as client:
        resp = await client.post(
            f"{base}/v1/files/upload-urls",
            headers=_mh_headers(),
            json={"items": [{"type": "video", "extension": extension}]},
        )
        _raise_for(resp, "magic hour upload-urls")
        item = resp.json()["items"][0]
        put = await client.put(item["upload_url"], content=data, headers={"Content-Type": content_type})
        _raise_for(put, "magic hour file upload")
        return item["file_path"]


async def magic_hour_submit(video: str, style: str, start_seconds: float, end_seconds: float) -> Submission:
    """`video` is a Magic Hour `file_path` or a public https URL ending in a video extension."""
    s = STYLES[style]
    body = {
        "name": f"erus-{uuid.uuid4().hex[:8]}",
        "start_seconds": start_seconds,
        "end_seconds": end_seconds,
        "assets": {"video_source": "file", "video_file_path": video},
        "style": {"art_style": s.magic_hour_art_style, "prompt": s.prompt, "prompt_type": "append_default"},
    }
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.post(
            f"{config.settings.magic_hour_base}/v1/video-to-video", headers=_mh_headers(), json=body
        )
    _raise_for(resp, "magic hour video-to-video")
    return Submission(external_id=resp.json()["id"])


async def magic_hour_poll(external_id: str) -> PollResult:
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.get(
            f"{config.settings.magic_hour_base}/v1/video-projects/{external_id}", headers=_mh_headers()
        )
    _raise_for(resp, "magic hour video-projects")
    data = resp.json()
    status = data.get("status")
    if status == "complete":
        downloads = data.get("downloads") or []
        url = downloads[0]["url"] if downloads else (data.get("download") or {}).get("url")
        if not url:
            raise ProviderError(f"magic hour project {external_id} complete without a download URL")
        return PollResult("done", url)
    if status == "error":
        err = data.get("error") or {}
        log.warning("magic hour project %s failed: %s", external_id, err)
        return PollResult("failed", error=err.get("message") or "The video could not be processed")
    if status == "canceled":
        return PollResult("failed", error="The job was canceled")
    return PollResult("processing")


# ---------------------------------------------------------------- Replicate
def _rep_headers() -> dict[str, str]:
    token = config.settings.replicate_token
    if not token:
        raise EngineNotConfigured("replicate")
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


async def replicate_submit(prompt: str, style: str) -> Submission:
    settings = config.settings
    full = f"{STYLES[style].prompt}. {prompt}"
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.post(
            f"{settings.replicate_base}/v1/models/{settings.replicate_model}/predictions",
            headers=_rep_headers(),
            json={"input": {"prompt": full, "prompt_optimizer": True}},
        )
    _raise_for(resp, "replicate create prediction")
    return Submission(external_id=resp.json()["id"])


async def replicate_poll(external_id: str) -> PollResult:
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.get(
            f"{config.settings.replicate_base}/v1/predictions/{external_id}", headers=_rep_headers()
        )
    _raise_for(resp, "replicate get prediction")
    data = resp.json()
    status = data.get("status")
    if status == "succeeded":
        out = data.get("output")
        url = out if isinstance(out, str) else (out[0] if isinstance(out, list) and out else None)
        if not url:
            raise ProviderError(f"replicate prediction {external_id} succeeded without output")
        return PollResult("done", url)
    if status == "failed":
        log.warning("replicate prediction %s failed: %s", external_id, data.get("error"))
        return PollResult("failed", error="The video could not be generated")
    if status == "canceled":
        return PollResult("failed", error="The job was canceled")
    return PollResult("processing")


# ---------------------------------------------------------------- fal.ai
def _fal_headers() -> dict[str, str]:
    key = config.settings.fal_key
    if not key:
        raise EngineNotConfigured("fal")
    return {"Authorization": f"Key {key}"}


def _check_fal_url(url: str) -> str:
    """Only follow polling URLs on fal's own queue host (they come from the provider response)."""
    expected = urlsplit(config.settings.fal_queue_base).hostname
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != expected:
        raise ProviderError(f"unexpected fal polling URL: {url}")
    return url


def image_data_uri(data: bytes, content_type: str) -> str:
    return f"data:{content_type};base64,{base64.b64encode(data).decode()}"


async def fal_submit(image_url: str, motion: str, duration: str) -> Submission:
    """`image_url` is a public https URL or a data: URI."""
    settings = config.settings
    async with httpx.AsyncClient(timeout=UPLOAD_TIMEOUT) as client:
        resp = await client.post(
            f"{settings.fal_queue_base}/{settings.fal_model}",
            headers=_fal_headers(),
            json={"image_url": image_url, "prompt": motion, "duration": duration},
        )
    _raise_for(resp, "fal submit")
    data = resp.json()
    return Submission(
        external_id=data["request_id"],
        status_url=_check_fal_url(data["status_url"]),
        response_url=_check_fal_url(data["response_url"]),
    )


async def fal_poll(external_id: str, status_url: str, response_url: str) -> PollResult:
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.get(_check_fal_url(status_url), headers=_fal_headers())
        _raise_for(resp, "fal status")
        st = resp.json()
        if st.get("status") != "COMPLETED":
            return PollResult("processing")
        if st.get("error"):
            log.warning("fal request %s failed: %s (%s)", external_id, st.get("error"), st.get("error_type"))
            return PollResult("failed", error="The video could not be generated")
        res = await client.get(_check_fal_url(response_url), headers=_fal_headers())
    if res.status_code in (400, 404, 422):
        # fal reports model errors (e.g. invalid image, content policy) on the result request.
        log.warning("fal request %s result error: HTTP %s %s", external_id, res.status_code, res.text[:500])
        return PollResult("failed", error="The video could not be generated")
    _raise_for(res, "fal result")
    url = ((res.json() or {}).get("video") or {}).get("url")
    if not url:
        raise ProviderError(f"fal request {external_id} completed without a video URL")
    return PollResult("done", url)


def configured_engines() -> dict[str, bool]:
    s = config.settings
    return {"magic_hour": bool(s.magic_hour_api_key), "replicate": bool(s.replicate_token), "fal": bool(s.fal_key)}
