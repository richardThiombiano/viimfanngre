import hmac

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, services
from ..db import get_db
from ..models import Customer, ScanLog, Sticker, User
from ..security import hash_code, normalize_code, record_fail, too_many, verify_password
from ..web import (CLIENT_COOKIE, SESSION_COOKIE, client_ip, new_session, redirect, render,
                   require_client, session_limit, session_user, set_session)

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    return render(request, "public/home.html")


@router.get("/healthz")
def healthz():
    return {"ok": True}


# --- connexion de l'équipe --------------------------------------------------
@router.get("/connexion", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/agent"):
    return render(request, "public/login.html", next=next)


@router.post("/connexion", response_class=HTMLResponse)
async def login(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    nxt = str(form.get("next", "/agent"))
    nxt = nxt if nxt.startswith("/") and not nxt.startswith("//") else "/agent"
    keys = [f"login:{client_ip(request)}", f"login:{email}"]
    if any(too_many(k) for k in keys):
        return render(request, "public/login.html", 429, next=nxt, email=email,
                      error="Trop d'essais. Réessayez dans 15 minutes.")
    user = db.scalar(select(User).where(User.email == email))
    if not (user and user.active and verify_password(user.password_hash, password)):
        for k in keys:
            record_fail(k)
        return render(request, "public/login.html", 401, next=nxt, email=email,
                      error="E-mail ou mot de passe incorrect.")
    if user.is_firefighter:
        # Un pompier n'a accès qu'aux fiches d'urgence : jamais à l'espace agent ou administration.
        nxt = nxt if nxt.startswith("/s/") else "/pompier"
    resp = redirect("/admin" if user.is_admin and nxt == "/agent" else nxt)
    set_session(resp, SESSION_COOKIE, new_session(uid=user.id), max_age=session_limit(user))
    return resp
@router.get("/pompier", response_class=HTMLResponse)
def firefighter_home(request: Request, db: Session = Depends(get_db)):
    user, sess = session_user(request, db)
    if not user:
        return redirect("/connexion?next=/pompier")
    if not user.is_firefighter:
        return redirect("/admin" if user.is_admin else "/agent")
    request.state.session = sess
    return render(request, "public/pompier.html", fighter=user)


@router.post("/deconnexion")
async def logout(request: Request):
    resp = redirect("/")
    resp.delete_cookie(SESSION_COOKIE)
    resp.delete_cookie(CLIENT_COOKIE)
    return resp


# --- page de scan -----------------------------------------------------------
def _can_view_card(user: User | None) -> bool:
    """Seuls les sapeurs-pompiers (et l'équipe, pour tester) voient la fiche d'urgence d'un client."""
    return bool(user)
@router.get("/s/{token}", response_class=HTMLResponse)
def scan(token: str, request: Request, db: Session = Depends(get_db)):
    sticker = db.scalar(select(Sticker).where(Sticker.token == token[:40]))
    viewer, _ = session_user(request, db)
    headers = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}
    if not sticker:
        resp = render(request, "public/scan_unknown.html", 404)
    elif sticker.status == "stock":
        # Autocollant vierge : aucune information. Un agent connecté passe directement à l'activation.
        if viewer and not viewer.is_firefighter:
            return redirect(f"/agent/activer/{sticker.token}")
        resp = render(request, "public/scan_blank.html", token=sticker.token, show_login=not viewer)
    elif sticker.status != "active":
        db.add(ScanLog(sticker_id=sticker.id, result="inactive", user_id=viewer.id if viewer else None))
        db.commit()
        resp = render(request, "public/scan_inactive.html")
    elif not _can_view_card(viewer):
        # Visiteur non autorisé : aucune donnée personnelle. Le refus est consigné.
        db.add(ScanLog(sticker_id=sticker.id, result="restricted"))
        db.commit()
        resp = render(request, "public/scan_restricted.html", token=sticker.token,
                      number=config.EMERGENCY_NUMBER)
    else:
        db.add(ScanLog(sticker_id=sticker.id, result="ok", user_id=viewer.id))
        db.commit()
        customer = db.get(Customer, sticker.customer_id)
        resp = render(request, "public/scan.html", customer=customer, token=sticker.token)
    resp.headers.update(headers)
    return resp
@router.get("/s/{token}/photo")
def scan_photo(token: str, request: Request, db: Session = Depends(get_db)):
    """Photo affichée sur la page de scan : seulement si l'autocollant est actif et le visiteur autorisé."""
    sticker = db.scalar(select(Sticker).where(Sticker.token == token[:40]))
    viewer, _ = session_user(request, db)
    ok = bool(sticker and sticker.status == "active" and _can_view_card(viewer))
    customer = db.get(Customer, sticker.customer_id) if ok else None
    path = services.photo_file(customer.photo_path) if customer else None
    if not path:
        return HTMLResponse("Not found", status_code=404)
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"})
# --- espace client ----------------------------------------------------------
@router.get("/client/connexion", response_class=HTMLResponse)
def client_login_page(request: Request):
    return render(request, "client/login.html")


@router.post("/client/connexion", response_class=HTMLResponse)
async def client_login(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    phone = services.normalize_phone(str(form.get("phone", ""))) or ""
    code = str(form.get("code", ""))
    keys = [f"client:{client_ip(request)}", f"client:{phone}"]
    if any(too_many(k) for k in keys):
        return render(request, "client/login.html", 429, phone=phone,
                      error="Trop d'essais. Réessayez dans 15 minutes.")
    customer = db.scalar(select(Customer).where(Customer.phone == phone)) if phone else None
    ok = bool(customer and customer.access_hash and normalize_code(code) and hmac.compare_digest(
        hash_code(code, customer.access_salt), customer.access_hash))
    if not ok:
        for k in keys:
            record_fail(k)
        return render(request, "client/login.html", 401, phone=str(form.get("phone", "")),
                      error="Téléphone ou code d'accès incorrect.")
    resp = redirect("/client")
    set_session(resp, CLIENT_COOKIE, new_session(cid=customer.id))
    return resp


@router.get("/client", response_class=HTMLResponse)
def client_home(request: Request, customer: Customer = Depends(require_client)):
    return render(request, "client/fiche.html", customer=customer, errors=[],
                  saved=request.query_params.get("ok") == "1")


@router.post("/client/enregistrer", response_class=HTMLResponse)
async def client_save(request: Request, customer: Customer = Depends(require_client),
                      db: Session = Depends(get_db)):
    form = await request.form()
    errors: list[str] = []
    person = services.clean_person(form, errors, with_identity=False)
    contacts = services.clean_contacts(form, errors, own_phone=customer.phone)
    if errors:
        return render(request, "client/fiche.html", 422, customer=customer, errors=errors,
                      form_contacts=contacts, form_person=person)
    customer.blood_group, customer.allergy = person["blood_group"], person["allergy"]
    services.set_contacts(customer, contacts)
    db.commit()
    return redirect("/client?ok=1")


@router.post("/client/statut")
async def client_status(request: Request, customer: Customer = Depends(require_client),
                        db: Session = Depends(get_db)):
    s = customer.sticker
    if s:
        services.toggle_sticker(db, s, by_client=True)
    return redirect("/client")
