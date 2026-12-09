# Erus AI

FastAPI backend for three AI video features, deployable to Vercel:

| Feature | Endpoint | Provider |
|---|---|---|
| Video → anime | `POST /api/erus/video-to-anime` | Magic Hour |
| Text → character video | `POST /api/erus/text-to-character` | Replicate (`minimax/video-01`) |
| Photo → video | `POST /api/erus/photo-to-video` | fal.ai (Kling 1.6) |

Generation is asynchronous: a create call returns `202` with a `job_id`, and the
client polls `GET /api/erus/jobs/{job_id}` until `status` is `done` or `failed`.
Each poll checks the provider (at most once every few seconds per job), so no
background worker is needed. That matters on Vercel, which freezes functions between requests.

Interactive API docs are served at `/docs`.

## Deploying to Vercel

1. **Database:** create a Postgres database (Neon, Supabase or Vercel Postgres) and
   set `DATABASE_URL` to its connection string. Tables are created automatically.
   The app refuses to run on Vercel without one, because `/tmp` SQLite would silently lose jobs.
2. **Storage:** create a Vercel Blob store and connect it to the project. This sets
   `BLOB_READ_WRITE_TOKEN`. It is needed for two things: large uploads (the web page
   sends files straight to Blob, bypassing Vercel's ~4.5 MB request limit) and keeping
   finished videos, because provider download links expire. Uploaded source files are
   deleted once their job finishes.
3. **Keys:** set `ERUS_API_KEYS` (see below) and the provider keys for the features you want.
   A feature whose key is missing returns `503`.
4. Deploy. `vercel.json` routes all paths to `api/index.py` and allows 60 s per request.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ERUS_API_KEYS` | none, **required** | Comma-separated client keys. Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `ERUS_AUTH_DISABLED` | off | Set to `1` to skip auth (local development only). |
| `DATABASE_URL` | `./data/erus.db` locally | Postgres (`postgres://…`, converted to asyncpg) or any SQLAlchemy async URL. |
| `ERUS_MAGIC_HOUR_API_KEY` | none | Enables video → anime. |
| `ERUS_REPLICATE_TOKEN` | none | Enables text → character. |
| `ERUS_FAL_KEY` | none | Enables photo → video. |
| `BLOB_READ_WRITE_TOKEN` | none | Keeps results permanently on Vercel Blob. |
| `ERUS_DAILY_JOB_LIMIT` | `25` | Jobs per API key per rolling 24 h (`0` = unlimited). |
| `ERUS_MAX_DIRECT_VIDEO_MB` | `500` | Largest video the web page uploads (straight to Vercel Blob). |
| `ERUS_MAX_DIRECT_PHOTO_MB` | `25` | Largest photo the web page uploads (straight to Vercel Blob). |
| `ERUS_MAX_UPLOAD_MB` | `4` | Largest file sent *through* the API as multipart. Vercel rejects request bodies over ~4.5 MB. |
| `ERUS_MAX_VIDEO_SECONDS` | `15` | Longest clip sent to Magic Hour (cost control). |
| `ERUS_MAX_PROMPT_CHARS` | `1500` | Longest prompt / motion text. |
| `ERUS_JOB_TIMEOUT_SECONDS` | `1800` | Jobs still running after this are marked failed. |
| `ERUS_CORS_ORIGINS` | none | Comma-separated browser origins allowed to call the API. |
| `ERUS_REPLICATE_MODEL`, `ERUS_FAL_MODEL` | see `app/config.py` | Swap provider models without code changes. |
| `ERUS_LOG_LEVEL` | `INFO` | |

## Using the API

Send the key as `Authorization: Bearer <key>` or `X-API-Key: <key>`. Each key only
sees its own jobs.

```bash
# Video → anime. Files up to ERUS_MAX_UPLOAD_MB can be sent directly; larger
# videos must be uploaded to storage first and passed as video_url
# (a public https URL ending in .mp4/.mov/.webm/.m4v).
curl -H "X-API-Key: $KEY" -F video_url=https://example.com/clip.mp4 \
     -F style=Anime -F start_seconds=0 -F end_seconds=5 \
     https://your-app.vercel.app/api/erus/video-to-anime

# Text → character video
curl -H "X-API-Key: $KEY" -F prompt="a fox knight in silver armour" -F style=Chibi \
     https://your-app.vercel.app/api/erus/text-to-character

# Photo → video (photo=@file for JPEG/PNG/WebP, or photo_url=https://…); duration 5 or 10
curl -H "X-API-Key: $KEY" -F photo=@me.jpg -F motion="slow smile, hair moving" -F duration=5 \
     https://your-app.vercel.app/api/erus/photo-to-video

# Poll
curl -H "X-API-Key: $KEY" https://your-app.vercel.app/api/erus/jobs/<job_id>
```

**Large files from your own client:** call `POST /api/erus/uploads` through
`upload()` from `@vercel/blob/client` (`handleUploadUrl: "/api/erus/uploads"`, the API key in
`headers`, pathname `erus-uploads/video/<name>.mp4` or `erus-uploads/photo/<name>.jpg`), then pass
the returned URL as `video_url` / `photo_url`. The web page does exactly this.

`GET /api/erus/styles` lists the styles. `GET /api/erus/health` reports database, storage
and which engines are configured.

## Local development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # fill in keys, or set ERUS_AUTH_DISABLED=1
uvicorn api.index:app --reload
pytest                          # TEST_DATABASE_URL=postgres://… to test against Postgres
```

Provider calls are mocked in the tests. The request and response shapes were checked against
the official SDKs (magic-hour 0.107, replicate 1.0.7, fal-client 1.1, vercel_blob 0.6.2).
