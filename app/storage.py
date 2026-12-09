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


# ---------------------------------------------------------------- browser uploads
# Mirrors generateClientTokenFromReadWriteToken() in @vercel/blob 2.9 (client.js):
# the browser gets a short-lived token scoped to one pathname, size and content type,
# and uploads straight to Blob, bypassing Vercel's ~4.5 MB request body limit.
UPLOAD_PREFIX = "erus-uploads/"


def _store_id(read_write_token: str) -> str:
    parts = read_write_token.split("_")
    return parts[3] if len(parts) > 3 else ""


def generate_client_token(
    pathname: str,
    *,
    allowed_content_types: list[str],
    maximum_size_in_bytes: int,
    valid_seconds: int = 900,
) -> str:
    import base64
    import hashlib
    import hmac
    import json
    import time

    token = config.settings.blob_token
    store_id = _store_id(token)
    if not token or not store_id:
        raise StorageError("BLOB_READ_WRITE_TOKEN is missing or invalid")
    payload = base64.b64encode(
        json.dumps(
            {
                "pathname": pathname,
                "allowedContentTypes": allowed_content_types,
                "maximumSizeInBytes": maximum_size_in_bytes,
                "addRandomSuffix": True,
                "validUntil": int((time.time() + valid_seconds) * 1000),
            },
            separators=(",", ":"),
        ).encode()
    ).decode()
    signature = hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"vercel_blob_client_{store_id}_" + base64.b64encode(f"{signature}.{payload}".encode()).decode()


def is_own_upload(url: str | None) -> bool:
    """True for files our users uploaded to this app's Blob store."""
    if not url:
        return False
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and (parts.hostname or "").endswith(".blob.vercel-storage.com")
        and parts.path.startswith("/" + UPLOAD_PREFIX)
    )


async def delete_blob(url: str) -> None:
    """Best-effort removal of an uploaded source file once its job has finished."""
    settings = config.settings
    if not settings.blob_token or not is_own_upload(url):
        return
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=10)) as client:
            resp = await client.post(
                settings.blob_api_url.rstrip("/") + "/delete",
                headers={"authorization": f"Bearer {settings.blob_token}", "x-api-version": "12"},
                json={"urls": [url]},
            )
        if resp.status_code >= 400:
            log.warning("Blob delete failed for %s: HTTP %s", url, resp.status_code)
    except httpx.HTTPError:
        log.exception("Blob delete failed for %s", url)
