import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

ERUS_APP_NAME = "Erus AI"
ERUS_VERSION = "1.0.0"

# AI Providers
ERUS_MAGIC_HOUR_API_KEY = os.getenv("ERUS_MAGIC_HOUR_API_KEY", "")
ERUS_REPLICATE_TOKEN = os.getenv("ERUS_REPLICATE_TOKEN", "")
ERUS_FAL_KEY = os.getenv("ERUS_FAL_KEY", "")

MAGIC_HOUR_BASE = "https://api.magichour.ai/v1"
REPLICATE_BASE = "https://api.replicate.com/v1"
FAL_BASE = "https://queue.fal.run"

# Cloud DB (Turso)
TURSO_DATABASE_URL = os.getenv("TURSO_DATABASE_URL", "")
TURSO_AUTH_TOKEN = os.getenv("TURSO_AUTH_TOKEN", "")

# Cloud Storage (Vercel Blob)
BLOB_READ_WRITE_TOKEN = os.getenv("BLOB_READ_WRITE_TOKEN", "")

# Fallback Data Dir
_IS_VERCEL = bool(os.getenv("VERCEL"))
_DEFAULT_DATA = "/tmp/erus" if _IS_VERCEL else "./data"
DATA_DIR = Path(os.getenv("DATA_DIR", _DEFAULT_DATA)).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
OUTPUT_DIR = DATA_DIR / "outputs"
DB_PATH = DATA_DIR / "erus.db"

# Create dirs if running locally (ignored on Vercel)
for d in (DATA_DIR, UPLOAD_DIR, OUTPUT_DIR):
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
