import asyncio, logging, pathlib
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import OUTPUT_DIR, ERUS_APP_NAME, ERUS_VERSION
from app.database import init_db
from app.routes import router
from app.worker import worker_loop

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("erus")

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    log.info("DB initialized")
    task = asyncio.create_task(worker_loop())
    log.info("Worker spawned")
    try:
        yield
    finally:
        task.cancel()
        try: await task
        except asyncio.CancelledError: pass
        log.info("Worker stopped")

app = FastAPI(title=f"{ERUS_APP_NAME} API", version=ERUS_VERSION, lifespan=lifespan)

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(router)

app.mount("/media", StaticFiles(directory=str(OUTPUT_DIR)), name="media")

STATIC_INDEX = pathlib.Path(__file__).resolve().parent.parent / "static" / "index.html"

@app.get("/")
async def root():
    return FileResponse(str(STATIC_INDEX))
