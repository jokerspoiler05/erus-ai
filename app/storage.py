"""Re-hosting finished videos on Vercel Blob, so results outlive provider URLs."""

from __future__ import annotations

import logging
import uuid

import httpx

from app import config

log = logging.getLogger("erus.storage")


class StorageError(RuntimeError):
    pass


def storage_backend() -> str:
    return "vercel_blob" if config.settings.blob_token else "provider_urls"


async def _download(url: str, limit: int) -> tuple[bytes, str]:
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15), follow_redirects=True) as client:
        async with client.stream("GET", url) as resp:
            resp.raise_for_status()
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > limit:
                raise StorageError(f"result is {declared} bytes, over the {limit} byte limit")
            chunks: list[bytes] = []
            size = 0
            async for chunk in resp.aiter_bytes():
                size += len(chunk)
                if size > limit:
                    raise StorageError(f"result exceeds the {limit} byte limit")
                chunks.append(chunk)
            content_type = resp.headers.get("content-type", "video/mp4").split(";")[0].strip()
            return b"".join(chunks), content_type or "video/mp4"


async def _put_blob(pathname: str, data: bytes, content_type: str) -> str:
    settings = config.settings
    headers = {
        "authorization": f"Bearer {settings.blob_token}",
        "x-api-version": "12",
        "x-vercel-blob-access": "public",
        "x-add-random-suffix": "1",
        "x-content-type": content_type,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
        resp = await client.put(
            settings.blob_api_url.rstrip("/") + "/", params={"pathname": pathname}, headers=headers, content=data
        )
    if resp.status_code >= 400:
        raise StorageError(f"Vercel Blob upload failed: HTTP {resp.status_code} {resp.text[:300]}")
    return resp.json()["url"]


async def persist_result(provider_url: str, prefix: str) -> str:
    """Copy a provider's result into Blob storage and return the permanent URL.

    Falls back to the provider URL (and logs why) if Blob is not configured or
    the copy fails, so a finished job is never lost because of storage trouble.
    """
    settings = config.settings
    if not settings.blob_token:
        return provider_url
    try:
        data, content_type = await _download(provider_url, settings.max_result_bytes)
        ext = "mp4" if "mp4" in content_type else content_type.rsplit("/", 1)[-1] or "bin"
        return await _put_blob(f"erus/{prefix}/{uuid.uuid4().hex}.{ext}", data, content_type)
    except (httpx.HTTPError, StorageError, KeyError, ValueError):
        log.exception("Could not re-host result; returning provider URL")
        return provider_url
