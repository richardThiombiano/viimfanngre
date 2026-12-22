import hashlib
import hmac
import os
import secrets
import time

from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import config

_signer = URLSafeTimedSerializer(config.SECRET_KEY, salt="viim-cookie")


# --- mots de passe (scrypt, bibliothèque standard) -------------------------
def _scrypt(pw: str, salt: bytes) -> bytes:
    return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    return f"scrypt${salt.hex()}${_scrypt(pw, salt).hex()}"


_DUMMY = hash_password("dummy-password")


def verify_password(stored: str | None, pw: str) -> bool:
    """Prend le même temps que le compte existe ou non."""
    try:
        _, salt, digest = (stored or _DUMMY).split("$")
        ok = hmac.compare_digest(_scrypt(pw, bytes.fromhex(salt)).hex(), digest)
        return ok and stored is not None
    except Exception:
        return False


# --- code d'accès du client -------------------------------------------------
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sans I, O, 0, 1


def new_access_code() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_code(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def hash_code(code: str, salt: str) -> str:
    return hmac.new(config.SECRET_KEY.encode(), f"{salt}:{normalize_code(code)}".encode(),
                    hashlib.sha256).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(16)


# --- cookies signés ---------------------------------------------------------
def make_cookie(data: dict) -> str:
    return _signer.dumps(data)


def read_cookie(value: str | None, max_age: int) -> dict | None:
    if not value:
        return None
    try:
        return _signer.loads(value, max_age=max_age)
    except BadSignature:
        return None


def new_csrf() -> str:
    return secrets.token_urlsafe(24)


# --- limitation des essais (en mémoire : un seul processus) -----------------
_tries: dict[str, list[float]] = {}


def too_many(key: str) -> bool:
    now = time.time()
    _tries[key] = [t for t in _tries.get(key, []) if now - t < config.WINDOW]
    return len(_tries[key]) >= config.MAX_TRIES


def record_fail(key: str) -> None:
    _tries.setdefault(key, []).append(time.time())


def rate_limited(key: str, limit: int, window: int) -> bool:
    """Compte l'appel et dit si la limite est dépassée (en mémoire, un seul processus)."""
    now_ = time.time()
    hits = [t for t in _tries.get(key, []) if now_ - t < window]
    if len(hits) >= limit:
        _tries[key] = hits
        return True
    hits.append(now_)
    _tries[key] = hits
    return False
def reset_tries() -> None:
    _tries.clear()
