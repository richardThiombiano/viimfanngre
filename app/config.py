import os
from pathlib import Path


def _load_env_file() -> None:
    """Lit le fichier .env à la racine du projet (sans écraser les variables déjà définies)."""
    f = Path(__file__).resolve().parent.parent / ".env"
    if not f.is_file():
        return
    for line in f.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


_load_env_file()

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
COMMISSION_FCFA = int(os.environ.get("COMMISSION_FCFA", "0") or 0)  # commission par activation proposée par défaut
MAX_CONTACTS = 5
SESSION_MAX_AGE = 12 * 3600
FIREFIGHTER_SESSION_MAX_AGE = 7 * 24 * 3600  # les pompiers restent connectés 7 jours (intervention sans mot de passe à saisir)
EMERGENCY_NUMBER = os.environ.get("EMERGENCY_NUMBER", "18").strip() or "18"  # numéro des secours affiché aux visiteurs
MAX_TRIES, WINDOW = 5, 900  # 5 essais par 15 minutes

if ENV == "production" and SECRET_KEY == "dev-secret-change-me":
    raise RuntimeError("SECRET_KEY doit être défini en production.")
