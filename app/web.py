import hmac
import time
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from . import config, services
from .db import get_db
from .models import Customer, User
from .security import make_cookie, new_csrf, read_cookie

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE / "templates"))
templates.env.globals.update(
    fmt_phone=services.fmt_phone, qr_svg=services.qr_svg, scan_url=services.scan_url,
    BLOOD_GROUPS=services.BLOOD_GROUPS, RELATIONS=services.RELATIONS,
    RELATION_GROUPS=services.RELATION_GROUPS,
    PAYMENT_METHODS=services.PAYMENT_METHODS, PAYMENT_PROVIDERS=services.PAYMENT_PROVIDERS, PRICE=config.PRICE_FCFA,
    MAX_CONTACTS=config.MAX_CONTACTS, BASE_URL=config.BASE_URL, EMERGENCY_NUMBER=config.EMERGENCY_NUMBER,
)
def asset(path: str) -> str:
    """URL d'un fichier statique avec sa date de modification : le navigateur recharge après chaque mise à jour."""
    f = BASE / "static" / path
    return f"/static/{path}?v={int(f.stat().st_mtime)}" if f.exists() else f"/static/{path}"


templates.env.globals["asset"] = asset
templates.env.globals["today"] = lambda: services.now_date().isoformat()
templates.env.filters["fdate"] = lambda d: d.strftime("%d/%m/%Y %H:%M") if d else ""
templates.env.filters["fday"] = lambda d: d.strftime("%d/%m/%Y") if d else ""
templates.env.filters["isofr"] = lambda v: f"{v[8:10]}/{v[5:7]}/{v[:4]}" if v and len(v) == 10 else v
templates.env.filters["fage"] = lambda a: f"{a} an{'s' if a > 1 else ''}"
templates.env.filters["mask_id"] = lambda v: ("•" * max(len(v) - 3, 0) + v[-3:]) if len(v) > 4 else "•" * len(v)
templates.env.filters["fcfa"] = lambda n: f"{int(n):,}".replace(",", " ") + " FCFA"
templates.env.filters["initials"] = lambda s: "".join(w[0] for w in (s or "?").split()[:2]).upper()

SESSION_COOKIE = "viim_session"
CLIENT_COOKIE = "viim_client"
FLASH_COOKIE = "viim_flash"


class NeedLogin(Exception):
    def __init__(self, url: str):
        self.url = url


def render(request: Request, name: str, status: int = 200, **ctx):
    sess = getattr(request.state, "session", None) or {}
    ctx.update(request=request, user=getattr(request.state, "user", None),
               csrf=sess.get("csrf", ""), nav=ctx.get("nav", ""), status=status)
    return templates.TemplateResponse(request, name, ctx, status_code=status)


def redirect(url: str, status: int = 303) -> RedirectResponse:
    return RedirectResponse(url, status_code=status)


def session_limit(user: User) -> int:
    return config.FIREFIGHTER_SESSION_MAX_AGE if user.is_firefighter else config.SESSION_MAX_AGE
def set_session(response, name: str, data: dict, max_age: int | None = None) -> None:
    response.set_cookie(name, make_cookie(data), max_age=max_age or config.SESSION_MAX_AGE, httponly=True,
                        samesite="lax", secure=config.COOKIE_SECURE, path="/")
def session_user(request: Request, db: Session) -> tuple[User | None, dict | None]:
    """Compte de l'équipe connecté (agent, administrateur ou pompier), avec la durée de session propre à son rôle."""
    sess = read_cookie(request.cookies.get(SESSION_COOKIE), config.FIREFIGHTER_SESSION_MAX_AGE)
    user = db.get(User, sess["uid"]) if sess and "uid" in sess else None
    if not user or not user.active:
        return None, None
    if time.time() - sess.get("iat", 0) > session_limit(user):
        return None, None
    return user, sess


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


async def _check_csrf(request: Request, sess: dict) -> None:
    if request.method != "POST":
        return
    form = await request.form()
    sent = str(form.get("csrf", ""))
    if not sent or not hmac.compare_digest(sent, sess.get("csrf", "")):
        raise HTTPException(403, "Formulaire expiré. Rechargez la page et recommencez.")


async def require_agent(request: Request, db: Session = Depends(get_db)) -> User:
    user, sess = session_user(request, db)
    if not user:
        nxt = request.url.path if request.method == "GET" else "/agent"
        raise NeedLogin(f"/connexion?next={nxt}")
    if user.is_firefighter:
        raise HTTPException(403, "Ce compte sert uniquement à consulter les fiches d'urgence en scannant un casque.")
    request.state.session, request.state.user = sess, user
    await _check_csrf(request, sess)
    return user


async def require_admin(request: Request, user: User = Depends(require_agent)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Réservé aux administrateurs.")
    return user


async def require_client(request: Request, db: Session = Depends(get_db)) -> Customer:
    sess = read_cookie(request.cookies.get(CLIENT_COOKIE), config.SESSION_MAX_AGE)
    customer = db.get(Customer, sess["cid"]) if sess and "cid" in sess else None
    if not customer:
        raise NeedLogin("/client/connexion")
    request.state.session = sess
    await _check_csrf(request, sess)
    return customer


def new_session(**data) -> dict:
    return {**data, "csrf": new_csrf(), "iat": int(time.time())}
