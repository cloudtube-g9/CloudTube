import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


class Config:
    AWS_REGION = os.getenv("AWS_REGION", "us-east-1")

    RAW_BUCKET = os.getenv("RAW_BUCKET")
    HLS_BUCKET = os.getenv("HLS_BUCKET")
    VIDEOS_TABLE = os.getenv("VIDEOS_TABLE")

    COGNITO_USER_POOL_ID = os.getenv("COGNITO_USER_POOL_ID", "")
    COGNITO_CLIENT_ID = os.getenv("COGNITO_CLIENT_ID", "")
    COGNITO_DOMAIN = os.getenv("COGNITO_DOMAIN", "")
    APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:5000")
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY")

    AUTH_DISABLED = os.getenv("AUTH_DISABLED", "0") == "1"

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = APP_BASE_URL.startswith("https://")

    MAX_UPLOAD_SIZE = 5 * 1024**3
