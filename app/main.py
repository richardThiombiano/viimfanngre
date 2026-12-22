from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect, select, text
from starlette.exceptions import HTTPException

from . import config
from .db import Base, SessionLocal, engine
from .models import Sticker, User
from .routers import admin, agent, api, public, stats
from .security import hash_password
from .web import NeedLogin, redirect, render


def bootstrap_admin() -> None:
    """Crée le premier administrateur depuis ADMIN_EMAIL / ADMIN_PASSWORD, s'il n'y a aucun compte."""
    with SessionLocal() as db:
        if db.scalar(select(User.id).limit(1)) or not (config.ADMIN_EMAIL and config.ADMIN_PASSWORD):
            return
        db.add(User(name="Administrateur", email=config.ADMIN_EMAIL, role="admin",
                    point_of_sale="Avira Labs", password_hash=hash_password(config.ADMIN_PASSWORD)))
        db.commit()


def migrate() -> None:
    """Ajoute les colonnes apparues après la première version (bases existantes)."""
    wanted = {
        "customers": {"birth_date": "DATE", "id_number": "VARCHAR(40) DEFAULT ''",
                      "photo_path": "VARCHAR(60) DEFAULT ''"},
        "payments": {"provider": "VARCHAR(20) DEFAULT ''"},
        "stickers": {"batch_id": "INTEGER REFERENCES batches(id)", "activated_at": "TIMESTAMP"},
        "scan_logs": {"user_id": "INTEGER REFERENCES users(id)"},
    }
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, columns in wanted.items():
            if not insp.has_table(table):
                continue
            existing = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        _allow_blank_stickers(conn, insp)
def _allow_blank_stickers(conn, insp) -> None:
    """stickers.customer_id devient facultatif (autocollants en stock, sans client)."""
    if not insp.has_table("stickers"):
        return
    cols = {c["name"]: c for c in insp.get_columns("stickers")}
    if "customer_id" not in cols or cols["customer_id"]["nullable"]:
        return
    if conn.dialect.name != "sqlite":
        conn.execute(text("ALTER TABLE stickers ALTER COLUMN customer_id DROP NOT NULL"))
        return
    # SQLite ne sait pas modifier une colonne : on reconstruit la table en gardant les données.
    index_names = [ix["name"] for ix in insp.get_indexes("stickers") if ix["name"]]
    conn.execute(text("PRAGMA legacy_alter_table=ON"))
    conn.execute(text("ALTER TABLE stickers RENAME TO stickers_old"))
    for name in index_names:
        conn.execute(text(f'DROP INDEX IF EXISTS "{name}"'))
    Sticker.__table__.create(conn)
    keep = ", ".join(c for c in cols if c in Sticker.__table__.c)
    conn.execute(text(f"INSERT INTO stickers ({keep}) SELECT {keep} FROM stickers_old"))
    conn.execute(text("DROP TABLE stickers_old"))
    conn.execute(text("PRAGMA legacy_alter_table=OFF"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    migrate()
    bootstrap_admin()
    yield


app = FastAPI(title="QR VIIM FAANGRÉ", docs_url=None, redoc_url=None, openapi_url=None,
              lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(public.router)
app.include_router(agent.router)
app.include_router(admin.router)
app.include_router(api.router)
app.include_router(stats.router)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    h = resp.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "no-referrer"
    h["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
    if config.COOKIE_SECURE:
        h["Strict-Transport-Security"] = "max-age=31536000"
    return resp


@app.exception_handler(NeedLogin)
async def need_login(request: Request, exc: NeedLogin):
    return redirect(exc.url)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code,
                            headers={"Cache-Control": "no-store"})
    if exc.status_code in (400, 403, 404):
        return render(request, "public/error.html", exc.status_code, message=exc.detail)
    return HTMLResponse(str(exc.detail), status_code=exc.status_code)
