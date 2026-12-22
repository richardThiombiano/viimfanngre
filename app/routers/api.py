"""API JSON de l'application mobile : activation d'autocollants (agents) et consultation des fiches d'urgence (sapeurs-pompiers)."""
import re
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session
from .. import config, services
from ..db import get_db
from ..models import Contact, Customer, ScanLog, Sticker, User
from ..security import rate_limited, record_fail, too_many, verify_password
from ..web import client_ip
router = APIRouter(prefix="/api/agent")
TOKEN_MAX_AGE = 30 * 24 * 3600
MOBILE_ROLES = ("agent", "pompier")
_signer = URLSafeTimedSerializer(config.SECRET_KEY, salt="viim-mobile-token")
def _fingerprint(user: User) -> str:
    # Change si le mot de passe change : l'ancien jeton cesse alors de fonctionner.
    return user.password_hash[-12:]
def make_token(user: User) -> str:
    return _signer.dumps({"uid": user.id, "pv": _fingerprint(user)})
def require_mobile_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Agent ou sapeur-pompier avec un jeton valide."""
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    try:
        data = _signer.loads(token, max_age=TOKEN_MAX_AGE)
    except BadSignature:
        raise HTTPException(401, "Session expirée. Reconnectez-vous.")
    user = db.get(User, data.get("uid"))
    if not user or not user.active or user.role not in MOBILE_ROLES or data.get("pv") != _fingerprint(user):
        raise HTTPException(401, "Session expirée. Reconnectez-vous.")
    return user
def require_mobile_agent(user: User = Depends(require_mobile_user)) -> User:
    if user.role != "agent":
        raise HTTPException(403, "Réservé aux agents de terrain.")
    return user
def require_mobile_firefighter(user: User = Depends(require_mobile_user)) -> User:
    if not user.is_firefighter:
        raise HTTPException(403, "Réservé aux sapeurs-pompiers.")
    return user
def _user_json(u: User) -> dict:
    return {"name": u.name, "point_of_sale": u.point_of_sale, "role": u.role}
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
    if user.role not in MOBILE_ROLES:
        raise HTTPException(403, "Cette application est réservée aux agents de terrain et aux sapeurs-pompiers.")
    return {"token": make_token(user), "user": _user_json(user)}
@router.get("/me")
def me(user: User = Depends(require_mobile_user)):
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

# --- sapeurs-pompiers : fiche d'urgence ------------------------------------
def _mask_id(v: str) -> str:
    return ("•" * max(len(v) - 3, 0) + v[-3:]) if len(v) > 4 else "•" * len(v)
@router.get("/emergency")
def emergency(scan: str, user: User = Depends(require_mobile_firefighter), db: Session = Depends(get_db)):
    """Fiche d'urgence d'un autocollant actif. Chaque consultation est consignée au nom du pompier."""
    st = _sticker(db, scan)
    headers = {"Cache-Control": "no-store"}
    if not st:
        return JSONResponse({"state": "inconnu"}, headers=headers)
    if st.status == "stock":
        return JSONResponse({"state": "vierge", "code": st.code}, headers=headers)
    if st.status != "active":
        db.add(ScanLog(sticker_id=st.id, result="inactive", user_id=user.id))
        db.commit()
        return JSONResponse({"state": "inactif", "code": st.code}, headers=headers)
    db.add(ScanLog(sticker_id=st.id, result="ok", user_id=user.id))
    db.commit()
    c = db.get(Customer, st.customer_id)
    return JSONResponse({
        "state": "ok", "code": st.code, "token": st.token, "full_name": c.full_name, "first_name": c.first_name,
        "age": c.age, "birth_date": c.birth_date.isoformat() if c.birth_date else None,
        "blood_group": c.blood_group, "allergy": c.allergy,
        "id_number_masked": _mask_id(c.id_number) if c.id_number else "",
        "has_photo": bool(c.photo_path),
        # Aucun numéro dans la fiche : il n'est donné qu'au moment d'appeler (voir /emergency/{token}/call).
        "contacts": [{"id": k.id, "name": k.name, "relation": k.relation} for k in c.contacts],
    }, headers=headers)
@router.post("/emergency/{token}/call")
async def emergency_call(token: str, request: Request, user: User = Depends(require_mobile_firefighter),
                         db: Session = Depends(get_db)):
    """Donne le numéro à appeler (un contact, ou le conducteur si `contact_id` est vide) et le consigne au nom du pompier."""
    try:
        body = await request.json()
        raw = body.get("contact_id")
        contact_id = int(raw) if raw not in (None, "") else None
    except Exception:
        raise HTTPException(400, "Requête invalide.")
    if rate_limited(f"call:{user.id}", config.CALL_LIMIT, config.CALL_WINDOW):
        raise HTTPException(429, "Trop de demandes de numéro. Réessayez dans quelques minutes.")
    st = _sticker(db, token)
    c = db.get(Customer, st.customer_id) if st and st.status == "active" else None
    if not c:
        raise HTTPException(404, "Fiche introuvable ou autocollant désactivé.")
    if contact_id is None:
        phone = c.phone
    else:
        k = db.get(Contact, contact_id)
        if not k or k.customer_id != c.id:
            raise HTTPException(404, "Contact introuvable.")
        phone = k.phone
    db.add(ScanLog(sticker_id=st.id, result="call", user_id=user.id))
    db.commit()
    return JSONResponse({"phone": phone}, headers={"Cache-Control": "no-store"})
@router.get("/emergency/{token}/photo")
def emergency_photo(token: str, user: User = Depends(require_mobile_firefighter), db: Session = Depends(get_db)):
    st = _sticker(db, token)
    c = db.get(Customer, st.customer_id) if st and st.status == "active" else None
    path = services.photo_file(c.photo_path) if c else None
    if not path:
        raise HTTPException(404, "Photo introuvable.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
