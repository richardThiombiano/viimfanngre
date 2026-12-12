import csv
import io
from datetime import datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..db import get_db
from ..models import Batch, Customer, Payment, ScanLog, Sticker, User, now
from ..sheet import DEFAULT_PER_PAGE, LAYOUTS, sticker_sheet
from ..security import hash_password
from ..web import redirect, render, require_admin

router = APIRouter(prefix="/admin")


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request, user: User = Depends(require_admin),
              db: Session = Depends(get_db)):
    n = now()
    today = datetime.combine(n.date(), time.min)
    scalar = lambda stmt: db.scalar(stmt) or 0
    stats = {
        "customers": scalar(select(func.count(Customer.id))),
        "active": scalar(select(func.count(Sticker.id)).where(Sticker.status == "active")),
        "disabled": scalar(select(func.count(Sticker.id)).where(Sticker.status == "disabled")),
        "scans": scalar(select(func.count(ScanLog.id))),
        "scans24": scalar(select(func.count(ScanLog.id)).where(ScanLog.at >= n - timedelta(hours=24))),
        "revenue": scalar(select(func.sum(Payment.amount))),
        "today": scalar(select(func.count(Payment.id)).where(Payment.created_at >= today)),
        "stock": scalar(select(func.count(Sticker.id)).where(Sticker.status == "stock")),
    }
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    counts = {d.date(): 0 for d in days}
    for (at,) in db.execute(select(Payment.created_at).where(Payment.created_at >= days[0])):
        counts[at.date()] += 1
    peak = max(counts.values()) or 1
    chart = [{"label": d.strftime("%d/%m"), "n": counts[d.date()],
              "h": max(4, round(counts[d.date()] / peak * 100)) if counts[d.date()] else 2}
             for d in days]
    board = db.execute(
        select(User.name, User.point_of_sale, func.count(Payment.id))
        .join(Payment, Payment.agent_id == User.id).group_by(User.id)
        .order_by(func.count(Payment.id).desc()).limit(5)).all()
    scans = list(db.scalars(select(ScanLog).order_by(ScanLog.id.desc()).limit(6)))
    return render(request, "admin/dashboard.html", nav="admin", stats=stats, chart=chart,
                  board=board, scans=scans)


@router.get("/agents", response_class=HTMLResponse)
def agents(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.execute(
        select(User, func.count(Payment.id)).outerjoin(Payment, Payment.agent_id == User.id)
        .group_by(User.id).order_by(User.id)).all()
    return render(request, "admin/agents.html", nav="agents", rows=rows, errors=[], f={})


@router.post("/agents", response_class=HTMLResponse)
async def create_agent(request: Request, user: User = Depends(require_admin),
                       db: Session = Depends(get_db)):
    form = await request.form()
    g = lambda k: str(form.get(k, "")).strip()
    f = {"name": g("name"), "email": g("email").lower(), "point_of_sale": g("point_of_sale"),
         "role": "admin" if g("role") == "admin" else "agent"}
    password = str(form.get("password", ""))
    errors = []
    if not f["name"]:
        errors.append("Le nom est obligatoire.")
    if "@" not in f["email"] or len(f["email"]) > 120:
        errors.append("L'adresse e-mail est invalide.")
    elif db.scalar(select(User).where(User.email == f["email"])):
        errors.append("Cette adresse e-mail est déjà utilisée.")
    if len(password) < 10:
        errors.append("Le mot de passe doit contenir au moins 10 caractères.")
    if errors:
        rows = db.execute(select(User, func.count(Payment.id))
                          .outerjoin(Payment, Payment.agent_id == User.id)
                          .group_by(User.id).order_by(User.id)).all()
        return render(request, "admin/agents.html", 422, nav="agents", rows=rows, errors=errors, f=f)
    db.add(User(password_hash=hash_password(password), **f))
    db.commit()
    return redirect("/admin/agents")


def _agent(db: Session, uid: int) -> User:
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "Compte introuvable.")
    return u


@router.post("/agents/{uid}/statut")
async def toggle_agent(uid: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = _agent(db, uid)
    if u.id == user.id:
        raise HTTPException(400, "Vous ne pouvez pas désactiver votre propre compte.")
    u.active = not u.active
    db.commit()
    return redirect("/admin/agents")


@router.post("/agents/{uid}/mot-de-passe")
async def reset_password(uid: int, request: Request, user: User = Depends(require_admin),
                         db: Session = Depends(get_db)):
    form = await request.form()
    password = str(form.get("password", ""))
    if len(password) < 10:
        raise HTTPException(400, "Le mot de passe doit contenir au moins 10 caractères.")
    _agent(db, uid).password_hash = hash_password(password)
    db.commit()
    return redirect("/admin/agents")


@router.get("/scans", response_class=HTMLResponse)
def scans(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    logs = list(db.scalars(select(ScanLog).order_by(ScanLog.id.desc()).limit(200)))
    names = {c.id: c.full_name for c in db.scalars(select(Customer))}
    return render(request, "admin/scans.html", nav="scans", logs=logs, names=names)


def _csv(filename: str, header: list[str], rows) -> StreamingResponse:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return StreamingResponse(iter([buf.getvalue().encode("utf-8-sig")]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/export/clients.csv")
def export_clients(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    safe = services.csv_safe
    rows = []
    for c in db.scalars(select(Customer).order_by(Customer.id)):
        s = c.sticker
        rows.append([c.id, safe(c.first_name), safe(c.last_name), c.phone,
                     c.birth_date.isoformat() if c.birth_date else "", safe(c.id_number), c.blood_group,
                     safe(c.allergy), len(c.contacts), s.code if s else "", s.status if s else "",
                     safe(c.agent.name) if c.agent else "", c.created_at.isoformat(sep=" ")])
    return _csv("clients.csv", ["id", "prenom", "nom", "telephone", "date_naissance", "piece_identite", "groupe_sanguin", "allergie",
                                "nb_contacts", "autocollant", "statut", "agent", "enregistre_le"], rows)


@router.get("/export/scans.csv")
def export_scans(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = [[l.at.isoformat(sep=" "), l.sticker.code, l.result]
            for l in db.scalars(select(ScanLog).order_by(ScanLog.id))]
    return _csv("scans.csv", ["date", "autocollant", "resultat"], rows)

# --- lots d'autocollants vierges ---------------------------------------------
def _batch(db: Session, bid: int) -> Batch:
    b = db.get(Batch, bid)
    if not b:
        raise HTTPException(404, "Lot introuvable.")
    return b
def _team(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.active.is_(True)).order_by(User.name)))
def _batch_rows(db: Session):
    counts: dict[int, dict[str, int]] = {}
    for bid, status, n in db.execute(select(Sticker.batch_id, Sticker.status, func.count(Sticker.id))
                                     .where(Sticker.batch_id.is_not(None))
                                     .group_by(Sticker.batch_id, Sticker.status)):
        counts.setdefault(bid, {})[status] = n
    batches = list(db.scalars(select(Batch).order_by(Batch.id.desc())))
    return [(b, counts.get(b.id, {})) for b in batches]
@router.get("/lots", response_class=HTMLResponse)
def batches(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return render(request, "admin/batches.html", nav="batches", rows=_batch_rows(db), team=_team(db),
                  errors=[], f={}, max_batch=services.MAX_BATCH)
@router.post("/lots", response_class=HTMLResponse)
async def create_batch(request: Request, user: User = Depends(require_admin),
                       db: Session = Depends(get_db)):
    form = await request.form()
    label = str(form.get("label", "")).strip()[:80]
    errors = []
    try:
        qty = int(str(form.get("quantity", "")).strip())
    except ValueError:
        qty = 0
    if not 1 <= qty <= services.MAX_BATCH:
        errors.append(f"La quantité doit être comprise entre 1 et {services.MAX_BATCH}.")
    agent = None
    if str(form.get("agent_id", "")).isdigit():
        agent = db.get(User, int(str(form.get("agent_id"))))
    if not agent or not agent.active:
        errors.append("Choisissez l'agent qui recevra ce lot.")
    if errors:
        return render(request, "admin/batches.html", 422, nav="batches", rows=_batch_rows(db),
                      team=_team(db), errors=errors, f={"label": label, "quantity": qty or "",
                      "agent_id": agent.id if agent else ""}, max_batch=services.MAX_BATCH)
    batch = services.create_batch(db, user, agent, qty, label)
    return redirect(f"/admin/lots/{batch.id}")
@router.get("/lots/{bid}", response_class=HTMLResponse)
def batch_detail(bid: int, request: Request, user: User = Depends(require_admin),
                 db: Session = Depends(get_db)):
    b = _batch(db, bid)
    counts: dict[str, int] = {}
    for st in b.stickers:
        counts[st.status] = counts.get(st.status, 0) + 1
    ids = [st.customer_id for st in b.stickers if st.customer_id]
    people = {c.id: c for c in db.scalars(select(Customer).where(Customer.id.in_(ids)))} if ids else {}
    names = {i: c.full_name for i, c in people.items()}
    activated_by = {i: (c.agent.name if c.agent else "—") for i, c in people.items()}
    return render(request, "admin/batch.html", nav="batches", b=b, counts=counts, names=names,
                  activated_by=activated_by, team=_team(db), layouts=sorted(LAYOUTS), default_per_page=DEFAULT_PER_PAGE)
@router.get("/lots/{bid}/planche.pdf")
def batch_sheet(bid: int, par_page: int = DEFAULT_PER_PAGE, seulement_stock: int = 1,
                user: User = Depends(require_admin), db: Session = Depends(get_db)):
    b = _batch(db, bid)
    items = [s for s in b.stickers if s.status == "stock" or not seulement_stock and s.status != "void"]
    if not items:
        raise HTTPException(400, "Aucun autocollant à imprimer dans ce lot.")
    per_page = par_page if par_page in LAYOUTS else DEFAULT_PER_PAGE
    pdf = sticker_sheet(items, per_page, title=f"{b.name} - autocollants QR VIIM")
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="lot-{b.id:03d}.pdf"',
        "Cache-Control": "no-store"})
@router.post("/lots/{bid}/agent")
async def batch_reassign(bid: int, request: Request, user: User = Depends(require_admin),
                         db: Session = Depends(get_db)):
    b = _batch(db, bid)
    form = await request.form()
    agent = db.get(User, int(str(form.get("agent_id")))) if str(form.get("agent_id", "")).isdigit() else None
    if not agent or not agent.active:
        raise HTTPException(400, "Choisissez un compte actif.")
    b.agent_id = agent.id
    db.commit()
    return redirect(f"/admin/lots/{bid}")
@router.post("/lots/{bid}/annuler-stock")
async def batch_void_all(bid: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    services.void_stickers(db, _batch(db, bid).stickers)
    return redirect(f"/admin/lots/{bid}")
@router.post("/autocollants/{sid}/annuler")
async def sticker_void(sid: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    st = db.get(Sticker, sid)
    if not st:
        raise HTTPException(404, "Autocollant introuvable.")
    if st.status != "stock":
        raise HTTPException(400, "Seul un autocollant en stock peut être annulé.")
    services.void_stickers(db, [st])
    return redirect(f"/admin/lots/{st.batch_id}")
