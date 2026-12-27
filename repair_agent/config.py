"""Settings. Values come from .env; everything except the keys has a default."""

import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

TIMEZONE = ZoneInfo("Asia/Kolkata")

POSTGRES_URL = os.getenv(
    "POSTGRES_URL", "postgresql://repair:repair_local_only@127.0.0.1:55432/repair"
)
MONGO_URL = os.getenv("MONGO_URL", "mongodb://127.0.0.1:57017")
MONGO_DB = os.getenv("MONGO_DB", "repair")

MODEL_NAME = os.getenv("MODEL_NAME", "claude-haiku-5-5")
MODEL_TIMEOUT_SECONDS = float(os.getenv("MODEL_TIMEOUT_SECONDS", "20"))
MODEL_MAX_RETRIES = int(os.getenv("MODEL_MAX_RETRIES", "1"))

EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

# Workers. A lease that is not renewed for this long is taken over by another worker.
LEASE_SECONDS = float(os.getenv("LEASE_SECONDS", "30"))
MAX_TAKEOVERS = 2
# The wait before the second try after "no answer". Short here; about two hours in real use.
RETRY_DELAY_SECONDS = float(os.getenv("RETRY_DELAY_SECONDS", "10"))
# The evening before the visits, in Indian time. Workers then give up slots that are still held for a human.
CUTOFF_TIME = time.fromisoformat(os.getenv("CUTOFF_TIME", "20:00"))

API_HOST = os.getenv("API_HOST", "127.0.0.1")
API_PORT = 8000

LANGSMITH_PROJECT = os.getenv("LANGSMITH_PROJECT", "repair-visit-agent")

SLOTS = ["09-11", "11-13", "14-16", "16-18"]


def tomorrow() -> date:
    return datetime.now(TIMEZONE).date() + timedelta(days=1)


def cutoff_for(visit_date: date) -> datetime:
    return datetime.combine(visit_date - timedelta(days=1), CUTOFF_TIME, TIMEZONE)
