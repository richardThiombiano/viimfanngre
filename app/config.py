import os

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./viim.db")
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
ENV = os.environ.get("ENV", "development")
COOKIE_SECURE = ENV == "production"
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip().lower()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

PHOTOS_DIR = os.environ.get("PHOTOS_DIR", "data/photos")
MAX_PHOTO_BYTES = 5 * 1024 * 1024
PRICE_FCFA = 2000
MAX_CONTACTS = 5
SESSION_MAX_AGE = 12 * 3600
MAX_TRIES, WINDOW = 5, 900  # 5 essais par 15 minutes

if ENV == "production" and SECRET_KEY == "dev-secret-change-me":
    raise RuntimeError("SECRET_KEY doit être défini en production.")
