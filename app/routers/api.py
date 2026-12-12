"""API JSON de l'application mobile des agents : connexion et activation d'autocollants uniquement."""
import re
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session
from .. import config, services
from ..db import get_db
from ..models import Sticker, User
from ..security import record_fail, too_many, verify_password
from ..web import client_ip
router = APIRouter(prefix="/api/agent")
TOKEN_MAX_AGE = 30 * 24 * 3600
_signer = URLSafeTimedSerializer(config.SECRET_KEY, salt="viim-mobile-token")
def _fingerprint(user: User) -> str:
    # Change si le mot de passe change : l'ancien jeton cesse alors de fonctionner.
    return user.password_hash[-12:]
def make_token(user: User) -> str:
    return _signer.dumps({"uid": user.id, "pv": _fingerprint(user)})
def require_mobile_agent(request: Request, db: Session = Depends(get_db)) -> User:
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    try:
        data = _signer.loads(token, max_age=TOKEN_MAX_AGE)
    except BadSignature:
        raise HTTPException(401, "Session expirée. Reconnectez-vous.")
    user = db.get(User, data.get("uid"))
    if not user or not user.active or user.role != "agent" or data.get("pv") != _fingerprint(user):
        raise HTTPException(401, "Session expirée. Reconnectez-vous.")
    return user
def _user_json(u: User) -> dict:
    return {"name": u.name, "point_of_sale": u.point_of_sale}
@router.post("/login")
async def login(request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
        email, password = str(body.get("email", "")).strip().lower(), str(body.get("password", ""))
    except Exception:
        raise HTTPException(400, "Requête invalide.")
    keys = [f"api-login:{client_ip(request)}", f"api-login:{email}"]
    if any(too_many(k) for k in keys):
        raise HTTPException(429, "Trop d'essais. Réessayez dans 15 minutes.")
    user = db.scalar(select(User).where(User.email == email))
    if not (user and user.active and verify_password(user.password_hash, password)):
        for k in keys:
            record_fail(k)
        raise HTTPException(401, "E-mail ou mot de passe incorrect.")
    if user.role != "agent":
        raise HTTPException(403, "Cette application est réservée aux agents de terrain.")
    return {"token": make_token(user), "user": _user_json(user)}
@router.get("/me")
def me(user: User = Depends(require_mobile_agent)):
    return {"user": _user_json(user)}
@router.get("/options")
def options(user: User = Depends(require_mobile_agent)):
    return {"price": config.PRICE_FCFA, "max_contacts": config.MAX_CONTACTS,
            "blood_groups": services.BLOOD_GROUPS,
            "relations": [{"group": g, "items": items} for g, items in services.RELATION_GROUPS],
            "payment_methods": services.PAYMENT_METHODS, "payment_providers": services.PAYMENT_PROVIDERS}
def _token_from(scanned: str) -> str:
    """Accepte le jeton seul ou l'adresse complète lue dans le QR code (…/s/<jeton>)."""
    m = re.search(r"/s/([A-Za-z0-9_\-]{8,40})", scanned)
    return m.group(1) if m else scanned.strip()[:40]
def _sticker(db: Session, scanned: str) -> Sticker | None:
    return db.scalar(select(Sticker).where(Sticker.token == _token_from(scanned)))
def _state(user: User, st: Sticker | None) -> str:
    if not st:
        return "inconnu"
    if st.status == "stock":
        return "activable" if services.can_activate(user, st) else "autre_agent"
    return "annule" if st.status == "void" else "deja_active"
@router.get("/stickers/lookup")
def lookup(scan: str, user: User = Depends(require_mobile_agent), db: Session = Depends(get_db)):
    """`scan` : le contenu du QR code (adresse complète) ou le jeton."""
    st = _sticker(db, scan)
    state = _state(user, st)
    return {"state": state, "code": st.code if st else None, "token": st.token if st else None}
@router.post("/stickers/{token}/activate")
async def activate(token: str, request: Request, user: User = Depends(require_mobile_agent),
                   db: Session = Depends(get_db)):
    st = _sticker(db, token)
    state = _state(user, st)
    if state != "activable":
        msgs = {"inconnu": "Autocollant inconnu.", "autre_agent": "Cet autocollant est confié à un autre agent.",
                "annule": "Cet autocollant a été annulé.", "deja_active": "Cet autocollant est déjà activé."}
        return JSONResponse({"error": msgs[state], "state": state}, status_code=409)
    form = await request.form()
    reg = await services.parse_registration(form, db)
    if reg["errors"]:
        return JSONResponse({"error": "Formulaire incomplet.", "errors": reg["errors"]}, status_code=422)
    person = reg["person"]
    if reg["photo"]:
        person["photo_path"] = services.save_photo(reg["photo"])
    try:
        customer, code = services.register_customer(db, user, person, reg["contacts"], reg["method"],
                                                    reg["reference"], reg["provider"], stock=st)
    except services.StickerTaken:
        services.delete_photo(person.get("photo_path", ""))
        return JSONResponse({"error": "Cet autocollant vient d'être activé par quelqu'un d'autre.",
                             "state": "deja_active"}, status_code=409)
    return JSONResponse({"customer_id": customer.id, "full_name": customer.full_name,
                         "phone": customer.phone, "sticker_code": st.code, "access_code": code,
                         "client_portal": f"{config.BASE_URL}/client"}, status_code=201,
                        headers={"Cache-Control": "no-store"})
