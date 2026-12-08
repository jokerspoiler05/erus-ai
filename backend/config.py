import os
from dotenv import load_dotenv

load_dotenv()

# Erus AI Configuration
ERUS_APP_NAME = "Erus AI"
ERUS_VERSION = "1.0.0"

ERUS_MAGIC_HOUR_API_KEY = os.getenv("ERUS_MAGIC_HOUR_API_KEY", "")
ERUS_REPLICATE_TOKEN = os.getenv("ERUS_REPLICATE_TOKEN", "")
ERUS_FAL_KEY = os.getenv("ERUS_FAL_KEY", "")

MAGIC_HOUR_BASE = "https://api.magichour.ai/v1"
REPLICATE_BASE = "https://api.replicate.com/v1"

UPLOAD_DIR = "erus_uploads"
OUTPUT_DIR = "erus_outputs"
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)