from datetime import datetime, time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..db import get_db
from ..models import Batch, Customer, Payment, ScanLog, Sticker, StickerEvent, User, now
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
    in_stock = db.scalar(select(func.count(Sticker.id)).where(
        Sticker.status == "stock", Sticker.batch.has(agent_id=user.id))) or 0
    return render(request, "agent/dashboard.html", nav="home", today=count(today),
                  month=count(month), total=total, recent=recent, in_stock=in_stock)


CLIENTS_PER_PAGE = 25
@router.get("/clients", response_class=HTMLResponse)
def clients(request: Request, q: str = "", page: int = 1, user: User = Depends(require_agent),
            db: Session = Depends(get_db)):
    rows, total, page = services.search_customers(db, q, page, CLIENTS_PER_PAGE)
    pages = max(1, -(-total // CLIENTS_PER_PAGE))
    return render(request, "agent/clients.html", nav="clients", q=q, customers=rows, total=total,
                  page=page, pages=pages, page_size=CLIENTS_PER_PAGE)
@router.get("/clients/nouveau", response_class=HTMLResponse)
def new_client(request: Request, user: User = Depends(require_agent)):
    return render(request, "agent/new.html", nav="new", errors=[], f={}, contacts=[], pay={}, stock=None)


async def _register(request: Request, user: User, db: Session, stock: Sticker | None):
    form = await request.form()
    reg = await services.parse_registration(form, db)
    errors, person, photo, contacts = reg["errors"], reg["person"], reg["photo"], reg["contacts"]
    method, reference, provider = reg["method"], reg["reference"], reg["provider"]
    if not errors and stock is not None and not services.can_activate(user, stock):
        errors.append("Cet autocollant n'est plus disponible : il a déjà été activé ou annulé.")
    if errors:
        return render(request, "agent/new.html", 422, nav="stock" if stock else "new", errors=errors,
                      f=person, contacts=contacts, stock=stock,
                      pay={"method": method, "provider": provider, "reference": reference})
    if photo:
        person["photo_path"] = services.save_photo(photo)
    try:
        customer, code = services.register_customer(db, user, person, contacts, method, reference,
                                                    provider, stock=stock)
    except services.StickerTaken:
        services.delete_photo(person.get("photo_path", ""))
        return render(request, "agent/new.html", 409, nav="stock", stock=stock, f=person,
                      contacts=contacts, pay={"method": method, "provider": provider, "reference": reference},
                      errors=["Cet autocollant vient d'être activé par quelqu'un d'autre."])
    resp = redirect(f"/agent/clients/{customer.id}/remise")
    _flash_code(resp, customer.id, code)
    return resp
@router.post("/clients/nouveau", response_class=HTMLResponse)
async def create_client(request: Request, user: User = Depends(require_agent),
                        db: Session = Depends(get_db)):
    return await _register(request, user, db, None)
# --- autocollants en stock : activation sur le terrain -------------------------
def _stock_sticker(db: Session, token: str) -> Sticker:
    st = db.scalar(select(Sticker).where(Sticker.token == token[:40]))
    if not st:
        raise HTTPException(404, "Autocollant introuvable.")
    return st
def _check_activation(user: User, st: Sticker) -> None:
    if st.status != "stock":
        raise HTTPException(400, "Cet autocollant est déjà activé ou a été annulé.")
    if not services.can_activate(user, st):
        raise HTTPException(403, "Cet autocollant est confié à un autre agent.")
PAGE_SIZE = 25
@router.get("/stock", response_class=HTMLResponse)
def stock(request: Request, agent: str = "", onglet: str = "activer", page: int = 1,
          user: User = Depends(require_agent), db: Session = Depends(get_db)):
    """Agent : son propre stock. Administrateur : vue globale de tous les agents (filtrable)."""
    focus = int(agent) if user.is_admin and agent.isdigit() else None
    if not user.is_admin:
        scope = [Sticker.batch.has(agent_id=user.id)]
    else:
        scope = [Sticker.batch.has(agent_id=focus)] if focus else [Sticker.batch_id.is_not(None)]
    counts = dict(db.execute(select(Sticker.status, func.count(Sticker.id)).where(*scope)
                             .group_by(Sticker.status)).all())
    tab = onglet if onglet in ("activer", "actives", "desactives") else "activer"
    # Les désactivés incluent les autocollants hors lot (ancien parcours) pour la vue globale de l'administrateur.
    scope_off = scope if (focus or not user.is_admin) else []
    n_disabled = db.scalar(select(func.count(Sticker.id)).where(*scope_off, Sticker.status == "disabled")) or 0
    if tab == "activer":
        where = [*scope, Sticker.status == "stock"]
        total = counts.get("stock", 0)
        stmt = select(Sticker).where(*where).order_by(Sticker.id)
    elif tab == "actives":
        where = [*scope, Sticker.activated_at.is_not(None)]
        total = db.scalar(select(func.count(Sticker.id)).where(*where)) or 0
        stmt = (select(Sticker, Customer).join(Customer, Customer.id == Sticker.customer_id)
                .where(*where).order_by(Sticker.activated_at.desc(), Sticker.id.desc()))
    else:
        total = n_disabled
        last_off = (select(StickerEvent.sticker_id, func.max(StickerEvent.id).label("eid"))
                    .where(StickerEvent.action == "disabled").group_by(StickerEvent.sticker_id).subquery())
        stmt = (select(Sticker, Customer, StickerEvent).join(Customer, Customer.id == Sticker.customer_id)
                .outerjoin(last_off, last_off.c.sticker_id == Sticker.id)
                .outerjoin(StickerEvent, StickerEvent.id == last_off.c.eid)
                .where(*scope_off, Sticker.status == "disabled")
                .order_by(StickerEvent.at.desc().nulls_last(), Sticker.id.desc()))
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(page, 1), pages)
    stmt = stmt.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)
    rows = list(db.scalars(stmt)) if tab == "activer" else db.execute(stmt).all()
    n_activated = counts.get("active", 0) + counts.get("disabled", 0) + counts.get("replaced", 0)
    summary = []
    if user.is_admin:
        per: dict[int, dict[str, int]] = {}
        for aid, status, n in db.execute(select(Batch.agent_id, Sticker.status, func.count(Sticker.id))
                                         .join(Sticker, Sticker.batch_id == Batch.id)
                                         .group_by(Batch.agent_id, Sticker.status)):
            per.setdefault(aid, {})[status] = n
        summary = [(u, per[u.id]) for u in db.scalars(select(User).where(User.id.in_(per)).order_by(User.name))]
    return render(request, "agent/stock.html", nav="stock", counts=counts, summary=summary, focus=focus,
                  tab=tab, rows=rows, total=total, page=page, pages=pages, page_size=PAGE_SIZE,
                  n_activated=n_activated, n_disabled=n_disabled)
@router.get("/activer/{token}", response_class=HTMLResponse)
def activate_page(token: str, request: Request, user: User = Depends(require_agent),
                  db: Session = Depends(get_db)):
    st = _stock_sticker(db, token)
    _check_activation(user, st)
    return render(request, "agent/new.html", nav="stock", errors=[], f={}, contacts=[], pay={}, stock=st)
@router.post("/activer/{token}", response_class=HTMLResponse)
async def activate(token: str, request: Request, user: User = Depends(require_agent),
                   db: Session = Depends(get_db)):
    st = _stock_sticker(db, token)
    _check_activation(user, st)
    return await _register(request, user, db, st)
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
    if s:
        services.toggle_sticker(db, s, user=user)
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
