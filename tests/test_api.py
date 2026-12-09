import json
from datetime import timedelta

import httpx
import pytest

from app import database
from app.models import Job, utcnow

MH = "https://api.magichour.ai"
REP = "https://api.replicate.com"
FAL = "https://queue.fal.run"
FAL_REQ = f"{FAL}/fal-ai/kling-video/requests/req-1"


# ---------------------------------------------------------------- basics
async def test_root_and_health(client):
    root = await client.get("/")
    assert root.status_code == 200
    assert root.headers["content-type"].startswith("text/html")
    assert "Erus" in root.text
    for asset, ctype in [("styles.css", "text/css"), ("app.js", "javascript"), ("favicon.svg", "image/svg")]:
        r = await client.get(f"/static/{asset}")
        assert r.status_code == 200 and ctype in r.headers["content-type"], asset
    r = await client.get("/api/erus/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "online"
    assert body["database"].endswith(":ok")
    assert body["engines"] == {"magic_hour": True, "replicate": True, "fal": True}


async def test_styles_listed(client):
    names = [s["name"] for s in (await client.get("/api/erus/styles")).json()["styles"]]
    assert "Anime" in names


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"X-API-Key": "wrong"}])
async def test_auth_required(client, headers):
    r = await client.get("/api/erus/jobs", headers=headers)
    assert r.status_code == 401


async def test_auth_fails_closed_without_keys(client, settings_factory):
    settings_factory(api_keys=[])
    r = await client.get("/api/erus/jobs", headers={"X-API-Key": "anything"})
    assert r.status_code == 503


async def test_vercel_without_database_url_is_503(client, settings_factory, auth):
    settings_factory(on_vercel=True, database_url="")
    await database.reset_for_tests()
    r = await client.get("/api/erus/jobs", headers=auth)
    assert r.status_code == 503
    assert r.json() == {"detail": "Service is not configured"}
    health = (await client.get("/api/erus/health")).json()
    assert health["database"] == "not_configured" and health["status"] == "degraded"


def test_postgres_url_normalized():
    url, args = database._normalize_url("postgres://u:p@host/db?sslmode=require&channel_binding=require")
    assert url == "postgresql+asyncpg://u:p@host/db"
    assert args == {"ssl": "require"}


# ---------------------------------------------------------------- video to anime
async def test_video_to_anime_upload_then_complete(client, auth, mock_api):
    mock_api.post(f"{MH}/v1/files/upload-urls").respond(
        200,
        json={
            "items": [
                {
                    "upload_url": "https://upload.example/put",
                    "file_path": "api-assets/x/video.mp4",
                    "expires_at": "2030-01-01T00:00:00Z",
                }
            ]
        },
    )
    put = mock_api.put("https://upload.example/put").respond(200)
    submit = mock_api.post(f"{MH}/v1/video-to-video").respond(200, json={"id": "proj-1", "credits_charged": 10})

    r = await client.post(
        "/api/erus/video-to-anime",
        headers=auth,
        files={"video": ("clip.mp4", b"\x00" * 1024, "video/mp4")},
        data={"style": "Comic Book", "end_seconds": "4"},
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    assert put.calls[0].request.content == b"\x00" * 1024

    body = json.loads(submit.calls[0].request.content)
    assert body["assets"] == {"video_source": "file", "video_file_path": "api-assets/x/video.mp4"}
    assert body["start_seconds"] == 0 and body["end_seconds"] == 4
    assert body["style"]["art_style"] == "Comic"
    assert submit.calls[0].request.headers["authorization"] == "Bearer mh"

    poll = mock_api.get(f"{MH}/v1/video-projects/proj-1")
    poll.respond(200, json={"status": "rendering", "downloads": []})
    r = await client.get(f"/api/erus/jobs/{job_id}", headers=auth)
    assert r.json()["status"] == "processing"

    poll.respond(200, json={"status": "complete", "downloads": [{"url": "https://cdn.mh/out.mp4", "expires_at": "x"}]})
    r = await client.get(f"/api/erus/jobs/{job_id}", headers=auth)
    assert r.json()["status"] == "done"
    assert r.json()["result_url"] == "https://cdn.mh/out.mp4"


async def test_video_to_anime_by_url(client, auth, mock_api):
    submit = mock_api.post(f"{MH}/v1/video-to-video").respond(200, json={"id": "proj-2"})
    r = await client.post(
        "/api/erus/video-to-anime", headers=auth, data={"video_url": "https://files.example/a.mov", "style": "Anime"}
    )
    assert r.status_code == 202, r.text
    assert json.loads(submit.calls[0].request.content)["assets"]["video_file_path"] == "https://files.example/a.mov"


@pytest.mark.parametrize(
    "data,code",
    [
        ({"video_url": "http://files.example/a.mp4"}, 422),
        ({"video_url": "https://files.example/a.exe"}, 422),
        ({"video_url": "https://files.example/a.mp4", "style": "Nope"}, 422),
        ({"video_url": "https://files.example/a.mp4", "start_seconds": "5", "end_seconds": "2"}, 422),
        ({"video_url": "https://files.example/a.mp4", "end_seconds": "999"}, 422),
        ({}, 422),
    ],
)
async def test_video_to_anime_validation(client, auth, mock_api, data, code):
    r = await client.post("/api/erus/video-to-anime", headers=auth, data=data)
    assert r.status_code == code, r.text
    assert not mock_api.calls


async def test_upload_too_large(client, auth, settings_factory):
    settings_factory(max_upload_mb=0.001)
    r = await client.post(
        "/api/erus/video-to-anime", headers=auth, files={"video": ("clip.mp4", b"\x00" * 5000, "video/mp4")}
    )
    assert r.status_code == 413


async def test_magic_hour_error_marks_failed(client, auth, mock_api):
    mock_api.post(f"{MH}/v1/video-to-video").respond(200, json={"id": "proj-3"})
    job_id = (
        await client.post("/api/erus/video-to-anime", headers=auth, data={"video_url": "https://f.example/a.mp4"})
    ).json()["job_id"]
    mock_api.get(f"{MH}/v1/video-projects/proj-3").respond(
        200, json={"status": "error", "error": {"code": "bad", "message": "Video has no frames"}}
    )
    r = await client.get(f"/api/erus/jobs/{job_id}", headers=auth)
    assert r.json()["status"] == "failed"
    assert r.json()["error"] == "Video has no frames"


async def test_provider_rejects_submission(client, auth, mock_api):
    mock_api.post(f"{MH}/v1/video-to-video").respond(400, json={"message": "secret internal detail"})
    r = await client.post("/api/erus/video-to-anime", headers=auth, data={"video_url": "https://f.example/a.mp4"})
    assert r.status_code == 502
    assert "secret" not in r.text
    jobs = (await client.get("/api/erus/jobs", headers=auth)).json()
    assert jobs[0]["status"] == "failed"


async def test_transient_poll_error_keeps_job_active(client, auth, mock_api):
    mock_api.post(f"{MH}/v1/video-to-video").respond(200, json={"id": "proj-4"})
    job_id = (
        await client.post("/api/erus/video-to-anime", headers=auth, data={"video_url": "https://f.example/a.mp4"})
    ).json()["job_id"]
    mock_api.get(f"{MH}/v1/video-projects/proj-4").respond(503)
    r = await client.get(f"/api/erus/jobs/{job_id}", headers=auth)
    assert r.status_code == 200
    assert r.json()["status"] == "processing"


async def test_engine_not_configured(client, auth, settings_factory, mock_api):
    settings_factory(magic_hour_api_key="")
    r = await client.post("/api/erus/video-to-anime", headers=auth, data={"video_url": "https://f.example/a.mp4"})
    assert r.status_code == 503
    assert not mock_api.calls


# ---------------------------------------------------------------- text to character
async def test_text_to_character(client, auth, mock_api):
    create = mock_api.post(f"{REP}/v1/models/minimax/video-01/predictions").respond(201, json={"id": "pred-1"})
    r = await client.post(
        "/api/erus/text-to-character", headers=auth, data={"prompt": "a fox knight", "style": "Chibi"}
    )
    assert r.status_code == 202, r.text
    sent = json.loads(create.calls[0].request.content)
    assert "a fox knight" in sent["input"]["prompt"]
    assert create.calls[0].request.headers["authorization"] == "Bearer rep"

    mock_api.get(f"{REP}/v1/predictions/pred-1").respond(
        200, json={"status": "succeeded", "output": "https://replicate.delivery/out.mp4"}
    )
    r = await client.get(f"/api/erus/jobs/{r.json()['job_id']}", headers=auth)
    assert r.json()["status"] == "done"
    assert r.json()["result_url"] == "https://replicate.delivery/out.mp4"


async def test_prompt_too_long(client, auth, mock_api):
    r = await client.post("/api/erus/text-to-character", headers=auth, data={"prompt": "x" * 5000})
    assert r.status_code == 422


# ---------------------------------------------------------------- photo to video
async def test_photo_to_video_upload_and_failure(client, auth, mock_api):
    submit = mock_api.post(f"{FAL}/fal-ai/kling-video/v1.6/standard/image-to-video").respond(
        200, json={"request_id": "req-1", "status_url": f"{FAL_REQ}/status", "response_url": FAL_REQ}
    )
    r = await client.post(
        "/api/erus/photo-to-video",
        headers=auth,
        files={"photo": ("me.png", b"\x89PNG....", "image/png")},
        data={"duration": "10"},
    )
    assert r.status_code == 202, r.text
    sent = json.loads(submit.calls[0].request.content)
    assert sent["image_url"].startswith("data:image/png;base64,")
    assert sent["duration"] == "10"
    assert submit.calls[0].request.headers["authorization"] == "Key fal"

    mock_api.get(f"{FAL_REQ}/status").respond(200, json={"status": "COMPLETED"})
    mock_api.get(FAL_REQ).respond(422, json={"detail": "image rejected"})
    r = await client.get(f"/api/erus/jobs/{r.json()['job_id']}", headers=auth)
    assert r.json()["status"] == "failed"


async def test_photo_to_video_success_with_blob(client, auth, mock_api, settings_factory):
    settings_factory(blob_token="blobtok")
    mock_api.post(f"{FAL}/fal-ai/kling-video/v1.6/standard/image-to-video").respond(
        200, json={"request_id": "req-1", "status_url": f"{FAL_REQ}/status", "response_url": FAL_REQ}
    )
    job_id = (
        await client.post("/api/erus/photo-to-video", headers=auth, data={"photo_url": "https://img.example/me.jpg"})
    ).json()["job_id"]
    status = mock_api.get(f"{FAL_REQ}/status")
    status.respond(200, json={"status": "IN_QUEUE", "queue_position": 2})
    assert (await client.get(f"/api/erus/jobs/{job_id}", headers=auth)).json()["status"] == "processing"

    status.respond(200, json={"status": "COMPLETED", "logs": []})
    mock_api.get(FAL_REQ).respond(200, json={"video": {"url": "https://v3.fal.media/out.mp4"}})
    mock_api.get("https://v3.fal.media/out.mp4").respond(200, content=b"VIDEO", headers={"content-type": "video/mp4"})
    blob = mock_api.put(url__startswith="https://vercel.com/api/blob/").respond(
        200, json={"url": "https://store.public.blob.vercel-storage.com/erus/photo/x.mp4", "pathname": "x"}
    )
    r = await client.get(f"/api/erus/jobs/{job_id}", headers=auth)
    assert r.json()["status"] == "done"
    assert r.json()["result_url"] == "https://store.public.blob.vercel-storage.com/erus/photo/x.mp4"
    req = blob.calls[0].request
    assert req.headers["authorization"] == "Bearer blobtok"
    assert req.headers["x-vercel-blob-access"] == "public"
    assert req.content == b"VIDEO"


async def test_untrusted_fal_polling_url_rejected(client, auth, mock_api):
    mock_api.post(f"{FAL}/fal-ai/kling-video/v1.6/standard/image-to-video").respond(
        200, json={"request_id": "r", "status_url": "https://evil.example/s", "response_url": "https://evil.example/r"}
    )
    r = await client.post("/api/erus/photo-to-video", headers=auth, data={"photo_url": "https://img.example/me.jpg"})
    assert r.status_code == 502


# ---------------------------------------------------------------- jobs, quotas, ownership
async def test_jobs_are_private_to_their_key(client, auth, other_auth, mock_api):
    mock_api.post(f"{REP}/v1/models/minimax/video-01/predictions").respond(201, json={"id": "pred-9"})
    job_id = (await client.post("/api/erus/text-to-character", headers=auth, data={"prompt": "hi"})).json()["job_id"]
    assert (await client.get(f"/api/erus/jobs/{job_id}", headers=other_auth)).status_code == 404
    assert (await client.get("/api/erus/jobs", headers=other_auth)).json() == []
    assert len((await client.get("/api/erus/jobs", headers=auth)).json()) == 1


async def test_daily_quota(client, auth, settings_factory, mock_api):
    settings_factory(daily_job_limit=2)
    mock_api.post(f"{REP}/v1/models/minimax/video-01/predictions").respond(201, json={"id": "p"})
    for _ in range(2):
        assert (
            await client.post("/api/erus/text-to-character", headers=auth, data={"prompt": "hi"})
        ).status_code == 202
    r = await client.post("/api/erus/text-to-character", headers=auth, data={"prompt": "hi"})
    assert r.status_code == 429


async def test_list_limit_bounds(client, auth):
    assert (await client.get("/api/erus/jobs?limit=1000", headers=auth)).status_code == 422


async def test_job_times_out(client, auth, mock_api):
    mock_api.post(f"{REP}/v1/models/minimax/video-01/predictions").respond(201, json={"id": "pred-old"})
    job_id = (await client.post("/api/erus/text-to-character", headers=auth, data={"prompt": "hi"})).json()["job_id"]
    async for db in database.get_session():
        job = await db.get(Job, job_id)
        job.created_at = utcnow() - timedelta(hours=2)
        await db.commit()
    poll = mock_api.get(f"{REP}/v1/predictions/pred-old").respond(200, json={"status": "processing"})
    r = await client.get(f"/api/erus/jobs/{job_id}", headers=auth)
    assert r.json()["status"] == "failed"
    assert r.json()["error"] == "Timed out"
    assert not poll.called


async def test_poll_is_throttled(client, auth, settings_factory, mock_api):
    settings_factory(poll_min_interval_seconds=60)
    mock_api.post(f"{REP}/v1/models/minimax/video-01/predictions").respond(201, json={"id": "pred-t"})
    job_id = (await client.post("/api/erus/text-to-character", headers=auth, data={"prompt": "hi"})).json()["job_id"]
    poll = mock_api.get(f"{REP}/v1/predictions/pred-t").respond(200, json={"status": "processing"})
    for _ in range(3):
        await client.get(f"/api/erus/jobs/{job_id}", headers=auth)
    assert poll.call_count == 1


async def test_unhandled_errors_are_generic(client, auth, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("db password is hunter2")

    monkeypatch.setattr("app.routes._check_quota", boom)
    transport = httpx.ASGITransport(app=client._transport.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post("/api/erus/text-to-character", headers=auth, data={"prompt": "hi"})
    assert r.status_code == 500
    assert "hunter2" not in r.text


def test_vercel_entrypoint_exports_app():
    from api.index import app as exported
    from app.main import app

    assert exported is app


# ---------------------------------------------------------------- direct uploads
BLOB_RW = "vercel_blob_rw_store123_secret"
UPLOAD_EVENT = {"type": "blob.generate-client-token", "payload": {"pathname": "erus-uploads/video/clip.mp4"}}


async def test_upload_token_issued(client, auth, settings_factory):
    import base64

    settings_factory(blob_token=BLOB_RW, max_direct_video_mb=500)
    r = await client.post("/api/erus/uploads", headers=auth, json=UPLOAD_EVENT)
    assert r.status_code == 200, r.text
    token = r.json()["clientToken"]
    assert r.json()["type"] == "blob.generate-client-token"
    assert token.startswith("vercel_blob_client_store123_")
    signature, payload = base64.b64decode(token.removeprefix("vercel_blob_client_store123_")).decode().split(".")
    claims = json.loads(base64.b64decode(payload))
    assert claims["pathname"] == "erus-uploads/video/clip.mp4"
    assert claims["maximumSizeInBytes"] == 500 * 1024 * 1024
    assert "video/mp4" in claims["allowedContentTypes"]
    assert claims["addRandomSuffix"] is True


@pytest.mark.parametrize(
    "pathname",
    ["clip.mp4", "erus-uploads/video/clip.exe", "erus-uploads/photo/clip.mp4", "erus-uploads/video/../x.mp4", ""],
)
async def test_upload_token_rejects_bad_paths(client, auth, settings_factory, pathname):
    settings_factory(blob_token=BLOB_RW)
    event = {"type": "blob.generate-client-token", "payload": {"pathname": pathname}}
    assert (await client.post("/api/erus/uploads", headers=auth, json=event)).status_code == 422


async def test_upload_token_requires_auth_and_blob(client, auth, settings_factory):
    settings_factory(blob_token=BLOB_RW)
    assert (await client.post("/api/erus/uploads", json=UPLOAD_EVENT)).status_code == 401
    settings_factory(blob_token="")
    assert (await client.post("/api/erus/uploads", headers=auth, json=UPLOAD_EVENT)).status_code == 503


async def test_uploaded_input_deleted_after_job(client, auth, settings_factory, mock_api):
    settings_factory(blob_token=BLOB_RW)
    upload = "https://store123.public.blob.vercel-storage.com/erus-uploads/video/clip-AbC123.mp4"
    submit = mock_api.post(f"{MH}/v1/video-to-video").respond(200, json={"id": "proj-up"})
    r = await client.post("/api/erus/video-to-anime", headers=auth, data={"video_url": upload})
    assert r.status_code == 202, r.text
    assert json.loads(submit.calls[0].request.content)["assets"]["video_file_path"] == upload

    mock_api.get(f"{MH}/v1/video-projects/proj-up").respond(
        200, json={"status": "complete", "downloads": [{"url": "https://cdn.mh/o.mp4"}]}
    )
    mock_api.get("https://cdn.mh/o.mp4").respond(200, content=b"V", headers={"content-type": "video/mp4"})
    mock_api.put(url__startswith="https://vercel.com/api/blob/").respond(200, json={"url": "https://x/o.mp4"})
    delete = mock_api.post("https://vercel.com/api/blob/delete").respond(200, json={})
    assert (await client.get(f"/api/erus/jobs/{r.json()['job_id']}", headers=auth)).json()["status"] == "done"
    assert json.loads(delete.calls[0].request.content) == {"urls": [upload]}


async def test_existing_table_gets_new_columns(tmp_path, settings_factory):
    import sqlalchemy as sa

    url = f"sqlite+aiosqlite:///{tmp_path}/old.db"
    settings_factory(database_url=url)
    await database.reset_for_tests()
    engine = sa.create_engine(f"sqlite:///{tmp_path}/old.db")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE jobs (id VARCHAR(32) PRIMARY KEY, owner VARCHAR(64), kind VARCHAR(20))"))
    await database.init_db()
    cols = {c["name"] for c in sa.inspect(engine).get_columns("jobs")}
    engine.dispose()
    assert {"input_url", "status_url", "completed_at", "engine", "status", "created_at"} <= cols
    await database.reset_for_tests()
