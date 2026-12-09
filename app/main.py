import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import config
from app.database import DatabaseNotConfigured
from app.routes import router as api_router

logging.basicConfig(
    level=config.settings.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("erus")

app = FastAPI(
    title=config.settings.app_name,
    description="Video-to-anime, text-to-character and photo-to-video generation.",
    version=config.settings.version,
)

if config.settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "X-API-Key", "Content-Type"],
    )

app.include_router(api_router)

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob: https:; media-src 'self' blob: https:; "
            "connect-src 'self' https://vercel.com; style-src 'self'; script-src 'self'; frame-ancestors 'none'",
        )
    return response


@app.exception_handler(DatabaseNotConfigured)
async def _db_not_configured(_: Request, exc: DatabaseNotConfigured):
    log.error("%s", exc)
    return JSONResponse(status_code=503, content={"detail": "Service is not configured"})


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
