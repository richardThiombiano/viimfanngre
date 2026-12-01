from datetime import datetime, time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..db import get_db
from ..models import Customer, Payment, ScanLog, User, now
from ..security import make_cookie, read_cookie
from ..web import FLASH_COOKIE, redirect, render, require_admin, require_agent

router = APIRouter(prefix="/agent")


def _customer(db: Session, cid: int) -> Customer:
    c = db.get(Customer, cid)
    if not c:
        raise HTTPException(404, "Client introuvable.")
    return c


def _flash_code(response, cid: int, code: str) -> None:
    """Le code d'accès n'est jamais stocké en clair : il voyage dans un cookie signé de 10 min."""
    response.set_cookie(FLASH_COOKIE, make_cookie({"cid": cid, "code": code}), max_age=600,
                        httponly=True, samesite="lax", path="/agent")


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request, user: User = Depends(require_agent),
              db: Session = Depends(get_db)):
    today = datetime.combine(now().date(), time.min)
    month = today.replace(day=1)
    count = lambda since: db.scalar(select(func.count(Payment.id)).where(
        Payment.agent_id == user.id, Payment.created_at >= since)) or 0
    total = db.scalar(select(func.count(Payment.id)).where(Payment.agent_id == user.id)) or 0
    recent = list(db.scalars(select(Customer).where(Customer.created_by == user.id)
                             .order_by(Customer.id.desc()).limit(6)))
    return render(request, "agent/dashboard.html", nav="home", today=count(today),
                  month=count(month), total=total, recent=recent)


@router.get("/clients", response_class=HTMLResponse)
def clients(request: Request, q: str = "", user: User = Depends(require_agent),
            db: Session = Depends(get_db)):
    return render(request, "agent/clients.html", nav="clients", q=q,
                  customers=services.find_customers(db, q))


@router.get("/clients/nouveau", response_class=HTMLResponse)
def new_client(request: Request, user: User = Depends(require_agent)):
    return render(request, "agent/new.html", nav="new", errors=[], f={}, contacts=[], pay={})


@router.post("/clients/nouveau", response_class=HTMLResponse)
async def create_client(request: Request, user: User = Depends(require_agent),
                        db: Session = Depends(get_db)):
    form = await request.form()
    errors: list[str] = []
    person = services.clean_person(form, errors)
    photo = await services.read_photo(form, errors)
    contacts = services.clean_contacts(form, errors, own_phone=person.get("phone", ""))
    method = str(form.get("method", ""))
    reference = str(form.get("reference", "")).strip()
    if method not in services.PAYMENT_METHODS:
        errors.append("Choisissez le mode de paiement.")
    provider = str(form.get("provider", "")) if method == "mobile_money" else ""
    if method == "mobile_money":
        if provider not in services.PAYMENT_PROVIDERS:
            errors.append("Choisissez l'opérateur Mobile Money.")
        if not reference:
            errors.append("Saisissez la référence de la transaction Mobile Money.")
    if not form.get("consent"):
        errors.append("Le consentement du client est nécessaire pour continuer.")
    if person.get("phone") and db.scalar(select(Customer).where(Customer.phone == person["phone"])):
        errors.append("Ce numéro est déjà enregistré. Ouvrez la fiche du client existante.")
    if errors:
        return render(request, "agent/new.html", 422, nav="new", errors=errors, f=person,
                      contacts=contacts, pay={"method": method, "provider": provider, "reference": reference})
    if photo:
        person["photo_path"] = services.save_photo(photo)
    customer, code = services.register_customer(db, user, person, contacts, method, reference, provider)
    resp = redirect(f"/agent/clients/{customer.id}/remise")
    _flash_code(resp, customer.id, code)
    return resp


@router.get("/clients/{cid}", response_class=HTMLResponse)
def detail(cid: int, request: Request, user: User = Depends(require_agent),
           db: Session = Depends(get_db)):
    c = _customer(db, cid)
    scans = list(db.scalars(select(ScanLog).where(ScanLog.sticker_id.in_([s.id for s in c.stickers]))
                            .order_by(ScanLog.id.desc()).limit(10)))
    return render(request, "agent/detail.html", nav="clients", c=c, scans=scans)


@router.get("/clients/{cid}/photo")
def photo(cid: int, user: User = Depends(require_agent), db: Session = Depends(get_db)):
    path = services.photo_file(_customer(db, cid).photo_path)
    if not path:
        raise HTTPException(404, "Aucune photo.")
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "private, no-store"})


@router.get("/clients/{cid}/remise", response_class=HTMLResponse)
def handover(cid: int, request: Request, user: User = Depends(require_agent),
             db: Session = Depends(get_db)):
    c = _customer(db, cid)
    flash = read_cookie(request.cookies.get(FLASH_COOKIE), 600)
    code = flash["code"] if flash and flash.get("cid") == cid else None
    resp = render(request, "agent/handover.html", nav="clients", c=c, code=code)
    if code:
        resp.delete_cookie(FLASH_COOKIE, path="/agent")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post("/clients/{cid}/code")
async def regenerate_code(cid: int, user: User = Depends(require_agent),
                          db: Session = Depends(get_db)):
    c = _customer(db, cid)
    code = services.set_access_code(c)
    db.commit()
    resp = redirect(f"/agent/clients/{cid}/remise")
    _flash_code(resp, cid, code)
    return resp


@router.post("/clients/{cid}/remplacer")
async def replace(cid: int, user: User = Depends(require_agent), db: Session = Depends(get_db)):
    services.replace_sticker(db, _customer(db, cid))
    return redirect(f"/agent/clients/{cid}/remise")


@router.post("/clients/{cid}/statut")
async def toggle(cid: int, user: User = Depends(require_agent), db: Session = Depends(get_db)):
    s = _customer(db, cid).sticker
    if s and s.status in ("active", "disabled"):
        s.status = "disabled" if s.status == "active" else "active"
        db.commit()
    return redirect(f"/agent/clients/{cid}")


@router.get("/clients/{cid}/modifier", response_class=HTMLResponse)
def edit_page(cid: int, request: Request, user: User = Depends(require_agent),
              db: Session = Depends(get_db)):
    return render(request, "agent/edit.html", nav="clients", c=_customer(db, cid), errors=[])


@router.post("/clients/{cid}/modifier", response_class=HTMLResponse)
async def edit(cid: int, request: Request, user: User = Depends(require_agent),
               db: Session = Depends(get_db)):
    c = _customer(db, cid)
    form = await request.form()
    errors: list[str] = []
    person = services.clean_person(form, errors)
    photo = await services.read_photo(form, errors)
    contacts = services.clean_contacts(form, errors, own_phone=person.get("phone", ""))
    other = db.scalar(select(Customer).where(Customer.phone == person.get("phone"),
                                             Customer.id != cid)) if person.get("phone") else None
    if other:
        errors.append("Ce numéro appartient déjà à un autre client.")
    if errors:
        return render(request, "agent/edit.html", 422, nav="clients", c=c, errors=errors,
                      form_person=person, form_contacts=contacts)
    for k in ("first_name", "last_name", "phone", "birth_date", "id_number", "blood_group", "allergy"):
        setattr(c, k, person[k])
    if photo:
        services.delete_photo(c.photo_path)
        c.photo_path = services.save_photo(photo)
    services.set_contacts(c, contacts)
    db.commit()
    return redirect(f"/agent/clients/{cid}")


@router.post("/clients/{cid}/supprimer")
async def delete(cid: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    c = _customer(db, cid)
    services.delete_photo(c.photo_path)
    ids = [s.id for s in c.stickers]
    if ids:
        db.query(ScanLog).filter(ScanLog.sticker_id.in_(ids)).delete(synchronize_session=False)
    db.delete(c)
    db.commit()
    return redirect("/agent/clients")
