"""Statistiques de performance des agents : vue globale ou agent par agent, sur une période au choix."""
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..db import get_db
from ..models import Batch, Contact, Customer, Payment, Sticker, User, now
from ..web import render, require_admin

router = APIRouter(prefix="/admin")

WEEKDAYS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
AGE_BUCKETS = [("Moins de 18 ans", 0, 17), ("18 – 29 ans", 18, 29), ("30 – 44 ans", 30, 44),
               ("45 – 59 ans", 45, 59), ("60 ans et plus", 60, 200)]
MAX_DAILY_DAYS = 45  # au-delà, la courbe est regroupée par mois


def _iso(v: str) -> date | None:
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def _period(du: str, au: str) -> tuple[date, date]:
    today = now().date()
    start, end = _iso(du) or today.replace(day=1), _iso(au) or today
    return (start, end) if start <= end else (end, start)


def _presets() -> list[tuple[str, str, str]]:
    t = now().date()
    first = t.replace(day=1)
    last_end = first - timedelta(days=1)
    return [("Aujourd'hui", t.isoformat(), t.isoformat()),
            ("7 derniers jours", (t - timedelta(days=6)).isoformat(), t.isoformat()),
            ("30 derniers jours", (t - timedelta(days=29)).isoformat(), t.isoformat()),
            ("Ce mois-ci", first.isoformat(), t.isoformat()),
            ("Mois dernier", last_end.replace(day=1).isoformat(), last_end.isoformat()),
            ("Cette année", t.replace(month=1, day=1).isoformat(), t.isoformat())]


def _delta(cur: int, prev: int) -> dict:
    """Évolution par rapport à la période précédente de même durée."""
    if prev == 0:
        return {"pct": None, "dir": "new" if cur else "flat"}
    pct = round((cur - prev) / prev * 100)
    return {"pct": pct, "dir": "up" if pct > 0 else "down" if pct < 0 else "flat"}


def _bars(items: list[tuple[str, int]], tip: str = "") -> list[dict]:
    peak = max((n for _, n in items), default=0) or 1
    return [{"label": label, "n": n, "h": max(4, round(n / peak * 100)) if n else 2} for label, n in items]


def _share(items: list[tuple[str, int]]) -> list[dict]:
    total = sum(n for _, n in items) or 1
    return [{"label": label, "n": n, "pct": round(n / total * 100)} for label, n in items if n]


def _series(rows, start: date, end: date) -> tuple[list[dict], str]:
    days = (end - start).days + 1
    if days <= MAX_DAILY_DAYS:
        count = Counter(r.created_at.date() for r in rows)
        items = [((start + timedelta(days=i)).strftime("%d/%m"), count[start + timedelta(days=i)]) for i in range(days)]
        return _bars(items), "par jour"
    count = Counter((r.created_at.year, r.created_at.month) for r in rows)
    items, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        items.append((f"{m:02d}/{y}", count[(y, m)]))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return _bars(items), "par mois"


@router.get("/stats-agents", response_class=HTMLResponse)
def agent_statistics(request: Request, du: str = "", au: str = "", agent: str = "",
                     user: User = Depends(require_admin), db: Session = Depends(get_db)):
    start, end = _period(du, au)
    days = (end - start).days + 1
    lo, hi = datetime.combine(start, time.min), datetime.combine(end + timedelta(days=1), time.min)
    prev_lo, prev_hi = lo - (hi - lo), lo
    focus = int(agent) if agent.isdigit() else None
    team = list(db.scalars(select(User).where(User.role == "agent").order_by(User.name)))
    if focus and not any(u.id == focus for u in team):
        focus_user = db.get(User, focus)  # un administrateur qui a aussi enregistré des clients
        if focus_user:
            team.append(focus_user)
        else:
            focus = None
    names = {u.id: u for u in team}

    # --- agrégats par agent : période courante et période précédente (SQL)
    def per_agent(a, b):
        out = {}
        for aid, n, total, active_days, last in db.execute(
                select(Payment.agent_id, func.count(Payment.id), func.coalesce(func.sum(Payment.amount), 0),
                       func.count(func.distinct(func.date(Payment.created_at))), func.max(Payment.created_at))
                .where(Payment.created_at >= a, Payment.created_at < b, Payment.agent_id.is_not(None))
                .group_by(Payment.agent_id)):
            out[aid] = {"n": n, "amount": total, "days": active_days, "last": last}
        return out

    cur, prev = per_agent(lo, hi), per_agent(prev_lo, prev_hi)
    for aid in cur:
        if aid not in names:
            u = db.get(User, aid)
            if u:
                names[aid] = u
    team_total = sum(v["n"] for v in cur.values())
    ranking = sorted(((names[a], v) for a, v in cur.items() if a in names), key=lambda t: (-t[1]["n"], t[0].name))
    ranked = [(u, v, _delta(v["n"], prev.get(u.id, {}).get("n", 0)),
               round(v["n"] / team_total * 100) if team_total else 0) for u, v in ranking]
    # agents sans aucune activation : affichés en bas du classement
    silent = [u for u in team if u.id not in cur and (focus is None or u.id == focus) and u.active]

    # --- activations détaillées de la sélection (Python : un seul passage)
    n_contacts = select(func.count(Contact.id)).where(Contact.customer_id == Customer.id).scalar_subquery()
    stmt = (select(Payment.created_at, Payment.amount, Payment.method, Payment.provider, Customer.birth_date,
                   Customer.photo_path, Customer.id_number, Customer.blood_group, n_contacts.label("nc"))
            .join(Customer, Customer.id == Payment.customer_id)
            .where(Payment.created_at >= lo, Payment.created_at < hi))
    if focus:
        stmt = stmt.where(Payment.agent_id == focus)
    rows = db.execute(stmt).all()
    n = len(rows)
    amount = sum(r.amount for r in rows)
    cash = sum(r.amount for r in rows if r.method == "especes")
    sel_cur = cur.get(focus, {"n": 0, "amount": 0, "days": 0, "last": None}) if focus else {
        "n": n, "amount": amount, "days": len({r.created_at.date() for r in rows}),
        "last": max((r.created_at for r in rows), default=None)}
    prev_n = prev.get(focus, {}).get("n", 0) if focus else sum(v["n"] for v in prev.values())

    series, grain = _series(rows, start, end)
    best = max(series, key=lambda b: b["n"], default=None)
    weekday = _bars([(WEEKDAYS[i], sum(1 for r in rows if r.created_at.weekday() == i)) for i in range(7)])
    hours = _bars([(f"{h}h", sum(1 for r in rows if r.created_at.hour == h)) for h in range(6, 23)])
    methods = _share([(services.PAYMENT_METHODS.get(k, k), c) for k, c in Counter(r.method for r in rows).most_common()])
    providers = _share([(services.PAYMENT_PROVIDERS.get(k, k), c)
                        for k, c in Counter(r.provider for r in rows if r.provider).most_common()])
    today = now().date()

    def age(b):
        return today.year - b.year - ((today.month, today.day) < (b.month, b.day))
    ages = Counter()
    for r in rows:
        if r.birth_date:
            a = age(r.birth_date)
            for label, lo_a, hi_a in AGE_BUCKETS:
                if lo_a <= a <= hi_a:
                    ages[label] += 1
    ages_share = _share([(label, ages[label]) for label, _, _ in AGE_BUCKETS])
    pct = lambda k: round(sum(1 for r in rows if k(r)) / n * 100) if n else 0
    quality = [("Photo", pct(lambda r: r.photo_path)), ("Pièce d'identité", pct(lambda r: r.id_number)),
               ("Groupe sanguin", pct(lambda r: r.blood_group)),
               ("2 contacts et +", pct(lambda r: r.nc >= 2))]
    avg_contacts = round(sum(r.nc for r in rows) / n, 1) if n else 0

    # --- stock des lots (état actuel, hors période) et délai d'activation
    stock_stmt = select(Sticker.status, func.count(Sticker.id)).join(Batch, Batch.id == Sticker.batch_id).group_by(Sticker.status)
    if focus:
        stock_stmt = stock_stmt.where(Batch.agent_id == focus)
    stock = dict(db.execute(stock_stmt).all())
    activated_total = stock.get("active", 0) + stock.get("disabled", 0) + stock.get("replaced", 0)
    handed_out = activated_total + stock.get("stock", 0)
    delay_stmt = (select(Sticker.activated_at, Batch.created_at)
                  .join(Batch, Batch.id == Sticker.batch_id).join(Customer, Customer.id == Sticker.customer_id)
                  .where(Sticker.activated_at >= lo, Sticker.activated_at < hi))
    if focus:
        delay_stmt = delay_stmt.where(Customer.created_by == focus)
    delays = [max(0.0, (a - b).total_seconds() / 86400) for a, b in db.execute(delay_stmt)]
    avg_delay = round(sum(delays) / len(delays), 1) if delays else None

    kpi = {"n": n, "delta": _delta(n, prev_n), "amount": amount, "cash": cash, "momo": amount - cash,
           "per_day": round(n / days, 1), "active_days": sel_cur["days"], "days": days,
           "best": best if best and best["n"] else None, "last": sel_cur["last"], "avg_delay": avg_delay,
           "avg_contacts": avg_contacts, "ticket": round(amount / n) if n else 0}
    rank_of = next((i + 1 for i, (u, _, _, _) in enumerate(ranked) if u.id == focus), None) if focus else None
    return render(request, "admin/agent_stats.html", nav="agentstats", du=start.isoformat(), au=end.isoformat(),
                  presets=_presets(), team=team, focus=focus, focus_user=names.get(focus) if focus else None,
                  kpi=kpi, series=series, grain=grain, weekday=weekday, hours=hours, methods=methods,
                  providers=providers, ages=ages_share, quality=quality, ranked=ranked, silent=silent,
                  rank_of=rank_of, n_ranked=len(ranked), stock=stock, activated_total=activated_total,
                  handed_out=handed_out, rate=round(activated_total / handed_out * 100) if handed_out else None,
                  prev_range=(prev_lo.date(), (prev_hi - timedelta(days=1)).date()))
