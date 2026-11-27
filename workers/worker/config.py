"""Standalone worker configuration. No Django imports or settings required."""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent

def env(name, default):
    value = os.getenv(name)
    return default if value is None else value

DATABASE = {
    "dbname": env("POSTGRES_DB", "zomato_db"),
    "user": env("POSTGRES_USER", os.getenv("USER", "postgres")),
    "password": env("POSTGRES_PASSWORD", ""),
    "host": env("POSTGRES_HOST", "/var/run/postgresql" if Path("/var/run/postgresql").exists() else "localhost"),
    "port": env("POSTGRES_PORT", "5432"),
}
REDIS_HOST = env("REDIS_HOST", "localhost")
REDIS_PORT = int(env("REDIS_PORT", "6379"))
REDIS_DB = int(env("REDIS_DB", "0"))
REDIS_PASSWORD = env("REDIS_PASSWORD", "")
REDIS_URL = env("REDIS_URL", f"redis://:{REDIS_PASSWORD}@{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}" if REDIS_PASSWORD else f"redis://{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}")
QUEUE_NAME = env("RQ_QUEUE", "default")
SLACK_WEBHOOK_URL = env("SLACK_WEBHOOK_URL", "")
SLACK_FILE = BASE_DIR / "slack_webhook.txt"
if not SLACK_WEBHOOK_URL and SLACK_FILE.exists():
    SLACK_WEBHOOK_URL = SLACK_FILE.read_text().strip()
SLACK_TIMEOUT = float(env("SLACK_WEBHOOK_TIMEOUT", "5"))

CLIENT_SETTINGS = {
    "REQUEST_TIMEOUT": int(env("REQUEST_TIMEOUT", "30")),
    "REQUEST_DELAY": float(env("REQUEST_DELAY", "0.2")),
    "PAGINATION_DELAY": float(env("PAGINATION_DELAY", "0.5")),
    "REVIEW_PAGE_DELAY": float(env("REVIEW_PAGE_DELAY", "0.5")),
    "REQUEST_THROTTLE": float(env("REQUEST_THROTTLE", "1.0")),
    "STATUS_RETRIES": int(env("STATUS_RETRIES", "2")),
    "STATUS_RETRY_DELAY": float(env("STATUS_RETRY_DELAY", "3")),
    "AUTH_RETRIES": int(env("AUTH_RETRIES", "4")),
    "AUTH_RETRY_DELAY": float(env("AUTH_RETRY_DELAY", "5")),
    "RETRYABLE_STATUSES": tuple(int(x) for x in env("RETRYABLE_STATUSES", "429,500,502,503,504").split(",") if x.strip()),
}
JOB_RETRIES = int(env("JOB_RETRIES", "3"))
JOB_RETRY_DELAY = float(env("JOB_RETRY_DELAY", "10"))
