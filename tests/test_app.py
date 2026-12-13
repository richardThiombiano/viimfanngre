import os
import re
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ["SECRET_KEY"] = "test-secret"
os.environ["ADMIN_EMAIL"] = "admin@test.bf"
os.environ["ADMIN_PASSWORD"] = "motdepasse-admin-1"
os.environ["PHOTOS_DIR"] = f"{_tmp}/photos"

import pytest
from fastapi.testclient import TestClient

if os.environ["DATABASE_URL"].startswith("postgres") and not os.environ["DATABASE_URL"].endswith("_test"):
    raise RuntimeError("Les tests vident la base : utilisez une base PostgreSQL dont le nom finit par _test.")

from app import security
from app.db import Base, engine
from app.main import app

Base.metadata.drop_all(engine)  # base de test toujours vide (utile avec PostgreSQL)


@pytest.fixture()
def client():
    security.reset_tries()
    with TestClient(app, follow_redirects=False) as c:
        yield c


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def login(c, email="admin@test.bf", password="motdepasse-admin-1"):
    return c.post("/connexion", data={"email": email, "password": password})


def png_bytes(size=(1200, 900)):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 40)).save(buf, "PNG")
    return buf.getvalue()


def customer_form(c, phone="70 12 34 56", method="especes", files=None, **extra):
    tok = csrf_of(c.get("/agent/clients/nouveau").text)
    data = {
        "csrf": tok, "first_name": "Issa", "last_name": "Sawadogo", "phone": phone,
        "blood_group": "O+", "allergy": "Pénicilline",
        "birth_date": "1990-05-14", "id_number": "B1234567",
        "contact_name": ["Aminata", "Moussa"], "contact_relation": ["Épouse", "Frère"],
        "contact_phone": ["71 00 00 01", "72 00 00 02"],
        "consent": "on", "method": method, "reference": "",
    }
    data.update(extra)
    return c.post("/agent/clients/nouveau", data=data, files=files)


def test_pages_require_login(client):
    for url in ["/agent", "/agent/clients", "/agent/clients/nouveau", "/admin", "/admin/agents"]:
        r = client.get(url)
        assert r.status_code == 303 and r.headers["location"].startswith("/connexion")


def test_login_errors_and_rate_limit(client):
    assert login(client, password="faux").status_code == 401
    for _ in range(6):
        login(client, password="faux")
    assert login(client).status_code == 429


def test_full_registration_scan_and_client_space(client):
    assert login(client).status_code == 303
    r = customer_form(client)
    assert r.status_code == 303
    loc = r.headers["location"]
    page = client.get(loc)
    assert page.status_code == 200
    token = re.search(r"/s/([A-Za-z0-9_\-]+)", page.text).group(1)
    code = re.search(r'class="code">([A-Z0-9]{4}-[A-Z0-9]{4})<', page.text).group(1)
    assert "<svg" in page.text and "VF-000001" in page.text
    # le code n'est montré qu'une fois
    assert 'class="code"' not in client.get(loc).text

    # page de scan publique (sans connexion)
    pub = TestClient(app, follow_redirects=False)
    s = pub.get(f"/s/{token}")
    assert s.status_code == 200
    assert "Issa Sawadogo" in s.text and "/photo" not in s.text  # sans photo : initiale
    from datetime import date
    t, b = date.today(), date(1990, 5, 14)
    age = t.year - b.year - ((t.month, t.day) < (b.month, b.day))
    assert f"{age} ans" in s.text and "14/05/1990" in s.text
    assert "B1234567" not in s.text and "•••••567" in s.text and "+226 70 12 34 56" in s.text
    assert "tel:+22671000001" in s.text and "O+" in s.text
    assert s.headers["cache-control"] == "no-store"
    assert pub.get("/s/inconnu").status_code == 404

    # espace client
    cl = TestClient(app, follow_redirects=False)
    assert cl.post("/client/connexion", data={"phone": "70123456", "code": "AAAA-AAAA"}).status_code == 401
    ok = cl.post("/client/connexion", data={"phone": "70 12 34 56", "code": code.lower()})
    assert ok.status_code == 303
    fiche = cl.get("/client")
    assert "Issa" in fiche.text
    tok = csrf_of(fiche.text)
    cl.post("/client/statut", data={"csrf": tok})
    assert "désactivé" in pub.get(f"/s/{token}").text
    assert "tel:" not in pub.get(f"/s/{token}").text
    cl.post("/client/statut", data={"csrf": tok})
    assert "tel:+22671000001" in pub.get(f"/s/{token}").text
    # sans csrf : refusé
    assert cl.post("/client/statut", data={}).status_code == 403


def test_validation_and_duplicates(client):
    login(client)
    bad = customer_form(client, phone="12", method="")
    assert bad.status_code == 422 and "invalide" in bad.text
    tok = csrf_of(client.get("/agent/clients/nouveau").text)
    r = client.post("/agent/clients/nouveau", data={
        "csrf": tok, "first_name": "A", "last_name": "B", "phone": "65 00 00 09",
        "contact_name": "", "contact_relation": "", "contact_phone": "",
        "method": "especes", "consent": "on"})
    assert r.status_code == 422 and "au moins un contact" in r.text
    r = customer_form(client, phone="65 00 00 10")
    assert r.status_code == 303
    dup = customer_form(client, phone="+226 65000010")
    assert dup.status_code == 422 and "déjà enregistré" in dup.text
    no_consent = customer_form(client, phone="65 00 00 11", consent="")
    assert no_consent.status_code == 422


def test_replace_and_deactivate(client):
    login(client)
    no_op = customer_form(client, phone="66 00 00 01", method="mobile_money", reference="MM123")
    assert no_op.status_code == 422 and "opérateur" in no_op.text
    bad_op = customer_form(client, phone="66 00 00 01", method="mobile_money", reference="MM123", provider="inconnu")
    assert bad_op.status_code == 422
    r = customer_form(client, phone="66 00 00 01", method="mobile_money", reference="MM123", provider="wave")
    cid = re.search(r"/clients/(\d+)/remise", r.headers["location"]).group(1)
    html = client.get(f"/agent/clients/{cid}/remise").text
    old = re.search(r"/s/([A-Za-z0-9_\-]+)", html).group(1)
    tok = csrf_of(client.get(f"/agent/clients/{cid}").text)
    assert client.post(f"/agent/clients/{cid}/remplacer", data={"csrf": tok}).status_code == 303
    html = client.get(f"/agent/clients/{cid}/remise").text
    new = re.search(r"/s/([A-Za-z0-9_\-]+)", html).group(1)
    assert old != new
    assert "tel:" not in client.get(f"/s/{old}").text
    assert "tel:" in client.get(f"/s/{new}").text


def test_agent_cannot_use_admin_and_admin_manages_team(client):
    login(client)
    tok = csrf_of(client.get("/admin/agents").text)
    r = client.post("/admin/agents", data={"csrf": tok, "name": "Awa Traoré", "email": "awa@test.bf",
                                           "password": "unmotdepasse1", "point_of_sale": "Ouaga 2000", "role": "agent"})
    assert r.status_code == 303
    agent = TestClient(app, follow_redirects=False)
    assert login(agent, "awa@test.bf", "unmotdepasse1").status_code == 303
    assert agent.get("/agent").status_code == 200
    assert agent.get("/admin").status_code == 403
    assert agent.get("/admin/export/clients.csv").status_code == 403
    # agent désactivé : plus d'accès
    uid = re.search(r"/admin/agents/(\d+)/statut", client.get("/admin/agents").text.split("awa@test.bf")[-1]).group(1)
    client.post(f"/admin/agents/{uid}/statut", data={"csrf": tok})
    assert agent.get("/agent").status_code == 303


def test_admin_dashboard_exports_and_delete(client):
    login(client)
    customer_form(client, phone="67 00 00 01", first_name="=cmd")
    assert client.get("/admin").status_code == 200
    assert client.get("/admin/scans").status_code == 200
    csv = client.get("/admin/export/clients.csv")
    assert csv.status_code == 200 and "'=cmd" in csv.text
    cid = re.search(r"/clients/(\d+)\"", client.get("/agent/clients?q=67").text).group(1)
    tok = csrf_of(client.get(f"/agent/clients/{cid}").text)
    assert client.post(f"/agent/clients/{cid}/supprimer", data={"csrf": tok}).status_code == 303
    assert client.get(f"/agent/clients/{cid}").status_code == 404


def test_new_fields_validation(client):
    login(client)
    r = customer_form(client, phone="68 00 00 01", birth_date="")
    assert r.status_code == 422 and "date de naissance" in r.text
    r = customer_form(client, phone="68 00 00 01", birth_date="2999-01-01")
    assert r.status_code == 422
    r = customer_form(client, phone="68 00 00 01", id_number="<script>")
    assert r.status_code == 422 and "pièce d'identité" in r.text
    # pièce d'identité facultative
    assert customer_form(client, phone="68 00 00 02", id_number="").status_code == 303


def test_photo_upload_private_and_cleaned(client):
    from pathlib import Path
    from PIL import Image
    login(client)
    bad = customer_form(client, phone="69 00 00 01", files={"photo": ("x.png", b"not an image", "image/png")})
    assert bad.status_code == 422 and "image valide" in bad.text
    big = customer_form(client, phone="69 00 00 01", files={"photo": ("x.png", b"0" * (5 * 1024 * 1024 + 10), "image/png")})
    assert big.status_code == 422 and "trop lourde" in big.text

    r = customer_form(client, phone="69 00 00 02", files={"photo": ("moi.png", png_bytes(), "image/png")})
    assert r.status_code == 303
    cid = re.search(r"/clients/(\d+)/remise", r.headers["location"]).group(1)
    photo = client.get(f"/agent/clients/{cid}/photo")
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
    assert "no-store" in photo.headers["cache-control"]
    files = list(Path(os.environ["PHOTOS_DIR"]).glob("*.jpg"))
    assert files and max(Image.open(files[0]).size) <= 800

    # la photo et la pièce d'identité ne sont jamais publiques
    token = re.search(r"/s/([A-Za-z0-9_\-]+)", client.get(f"/agent/clients/{cid}/remise").text).group(1)
    scan = TestClient(app, follow_redirects=False).get(f"/s/{token}").text
    assert f"/s/{token}/photo" in scan and "B1234567" not in scan and "•••••567" in scan
    pp = TestClient(app, follow_redirects=False).get(f"/s/{token}/photo")
    assert pp.status_code == 200 and pp.headers["content-type"] == "image/jpeg" and pp.headers["cache-control"] == "no-store"
    assert TestClient(app, follow_redirects=False).get("/s/inconnu/photo").status_code == 404
    # autocollant désactivé : la photo n'est plus servie
    tk = csrf_of(client.get(f"/agent/clients/{cid}").text)
    client.post(f"/agent/clients/{cid}/statut", data={"csrf": tk})
    assert TestClient(app, follow_redirects=False).get(f"/s/{token}/photo").status_code == 404
    client.post(f"/agent/clients/{cid}/statut", data={"csrf": tk})
    assert TestClient(app, follow_redirects=False).get(f"/agent/clients/{cid}/photo").status_code == 303

    detail = client.get(f"/agent/clients/{cid}").text
    assert "B1234567" in detail and "14/05/1990" in detail

    # suppression du client : le fichier disparaît
    tok = csrf_of(client.get(f"/agent/clients/{cid}").text)
    client.post(f"/agent/clients/{cid}/supprimer", data={"csrf": tok})
    assert not any(f.name for f in Path(os.environ["PHOTOS_DIR"]).glob("*.jpg")) or len(
        list(Path(os.environ["PHOTOS_DIR"]).glob("*.jpg"))) == len(files) - 1


def test_migration_adds_columns_to_old_database():
    import sqlite3
    from sqlalchemy import create_engine, inspect
    path = f"{_tmp}/old.db"
    con = sqlite3.connect(path)
    con.execute("create table customers (id integer primary key, first_name text)")
    con.commit(); con.close()
    from app import main
    old = main.engine
    main.engine = create_engine(f"sqlite:///{path}")
    try:
        main.migrate()
        cols = {c["name"] for c in inspect(main.engine).get_columns("customers")}
    finally:
        main.engine = old
    assert {"birth_date", "id_number", "photo_path"} <= cols
def _make_agent(admin, name, email):
    tok = csrf_of(admin.get("/admin/agents").text)
    admin.post("/admin/agents", data={"csrf": tok, "name": name, "email": email,
                                      "password": "unmotdepasse1", "point_of_sale": "Terrain", "role": "agent"})
    c = TestClient(app, follow_redirects=False)
    assert login(c, email, "unmotdepasse1").status_code == 303
    from app.db import SessionLocal
    from app.models import User
    from sqlalchemy import select
    with SessionLocal() as db:
        return c, db.scalar(select(User.id).where(User.email == email))
def _activation_data(c, url, phone):
    tok = csrf_of(c.get(url).text)
    return {"csrf": tok, "first_name": "Issa", "last_name": "Sawadogo", "phone": phone,
            "birth_date": "1990-05-14", "contact_name": ["Aminata"], "contact_relation": ["Épouse"],
            "contact_phone": ["71 00 00 01"], "consent": "on", "method": "especes"}
def test_blank_stickers_batch_activation_and_void(client):
    from app.db import SessionLocal
    from app.models import Sticker
    from sqlalchemy import select
    login(client)
    awa, awa_id = _make_agent(client, "Awa Test", "awa-lot@test.bf")
    moussa, _ = _make_agent(client, "Moussa Test", "moussa-lot@test.bf")
    tok = csrf_of(client.get("/admin/lots").text)
    # validation + agent obligatoire
    assert client.post("/admin/lots", data={"csrf": tok, "quantity": "0", "agent_id": ""}).status_code == 422
    r = client.post("/admin/lots", data={"csrf": tok, "quantity": "5", "agent_id": str(awa_id), "label": "Marché"})
    assert r.status_code == 303
    lot_url = r.headers["location"]
    page = client.get(lot_url).text
    assert "Marché" in page and page.count("VF-") >= 5
    # planche PDF : n par page
    for n in (6, 20):
        pdf = client.get(f"{lot_url}/planche.pdf?par_page={n}")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert not any(client.get(f"{lot_url}/planche.pdf?par_page=999").status_code != 200 for _ in [0])
    with SessionLocal() as db:
        toks = [s.token for s in db.scalars(select(Sticker).where(Sticker.batch_id == int(lot_url.rsplit('/', 1)[1])))]
        ids = [s.id for s in db.scalars(select(Sticker).where(Sticker.token.in_(toks)).order_by(Sticker.id))]
    # scan public : page vierge, aucune information
    anon = TestClient(app, follow_redirects=False)
    blank = anon.get(f"/s/{toks[0]}")
    assert blank.status_code == 200 and "non activé" in blank.text and "Issa" not in blank.text
    assert anon.get(f"/s/{toks[0]}/photo").status_code == 404
    assert anon.get(f"/agent/activer/{toks[0]}").status_code == 303  # connexion requise
    # l'agent du lot scanne : redirigé vers l'activation ; un autre agent est refusé
    assert awa.get(f"/s/{toks[0]}").headers["location"] == f"/agent/activer/{toks[0]}"
    assert moussa.get(f"/agent/activer/{toks[0]}").status_code == 403
    assert "Mon stock" in awa.get("/agent/stock").text and "VF-" in awa.get("/agent/stock").text
    # activation
    url = f"/agent/activer/{toks[0]}"
    r = awa.post(url, data=_activation_data(awa, url, "70 55 00 01"))
    assert r.status_code == 303 and r.headers["location"].endswith("/remise")
    assert "Autocollant" in awa.get(r.headers["location"]).text
    stock_page = awa.get("/agent/stock").text
    assert "Activés" in stock_page and "Issa Sawadogo" in stock_page and "Mon stock" in stock_page
    scan = anon.get(f"/s/{toks[0]}")
    assert "Issa Sawadogo" in scan.text and "Aminata" in scan.text
    # déjà activé : plus activable
    assert awa.get(url).status_code == 400
    # annulation d'un autocollant en stock, puis du reste du lot
    tok = csrf_of(client.get(lot_url).text)
    assert client.post(f"/admin/autocollants/{ids[1]}/annuler", data={"csrf": tok}).status_code == 303
    assert "inactif" in anon.get(f"/s/{toks[1]}").text.lower() or "désactivé" in anon.get(f"/s/{toks[1]}").text
    assert awa.get(f"/agent/activer/{toks[1]}").status_code == 400
    assert client.post(f"/admin/autocollants/{ids[0]}/annuler", data={"csrf": tok}).status_code == 400
    assert client.post(f"{lot_url}/annuler-stock", data={"csrf": tok}).status_code == 303
    with SessionLocal() as db:
        st = {s.id: s.status for s in db.scalars(select(Sticker).where(Sticker.id.in_(ids)))}
    assert st[ids[0]] == "active" and all(st[i] == "void" for i in ids[1:])
    assert client.get(f"{lot_url}/planche.pdf").status_code == 400  # plus rien en stock
    # un agent ne peut pas gérer les lots
    assert awa.get("/admin/lots").status_code == 403
def test_migration_makes_sticker_customer_optional():
    import sqlite3
    from sqlalchemy import create_engine, inspect
    path = f"{_tmp}/old2.db"
    con = sqlite3.connect(path)
    con.executescript("""
      create table customers (id integer primary key);
      create table stickers (id integer primary key, token varchar(32) not null, customer_id integer not null
        references customers(id), status varchar(10), created_at datetime);
      create unique index ix_stickers_token on stickers (token);
      create index ix_stickers_customer_id on stickers (customer_id);
      create table scan_logs (id integer primary key, sticker_id integer references stickers(id));
      insert into customers values (1); insert into stickers values (7, 'tok', 1, 'active', '2025-01-01 10:00:00');
      insert into scan_logs values (1, 7);""")
    con.commit(); con.close()
    from app import main
    old = main.engine
    main.engine = create_engine(f"sqlite:///{path}")
    try:
        main.migrate()
        cols = {c["name"]: c for c in inspect(main.engine).get_columns("stickers")}
        with main.engine.connect() as conn:
            from sqlalchemy import text
            row = conn.execute(text("select id, token, customer_id, status from stickers")).one()
            conn.execute(text("insert into stickers (id, token, status, created_at) values (8, 't2', 'stock', '2025-01-01')"))
    finally:
        main.engine = old
    assert cols["customer_id"]["nullable"] and {"batch_id", "activated_at"} <= set(cols)
    assert tuple(row) == (7, "tok", 1, "active")
def test_mobile_api_agents_only_activation(client):
    from app.db import SessionLocal
    from app.models import Sticker, User
    from sqlalchemy import select
    login(client)
    awa, awa_id = _make_agent(client, "Awa Mobile", "awa-mob@test.bf")
    _make_agent(client, "Moussa Mobile", "moussa-mob@test.bf")
    tok = csrf_of(client.get("/admin/lots").text)
    lot = client.post("/admin/lots", data={"csrf": tok, "quantity": "2", "agent_id": str(awa_id)}).headers["location"]
    with SessionLocal() as db:
        toks = [s.token for s in db.scalars(select(Sticker).where(Sticker.batch_id == int(lot.rsplit('/', 1)[1])))]
    api = TestClient(app, follow_redirects=False)
    # connexion : réservée aux agents
    assert api.post("/api/agent/login", json={"email": "admin@test.bf", "password": "motdepasse-admin-1"}).status_code == 403
    assert api.post("/api/agent/login", json={"email": "awa-mob@test.bf", "password": "faux"}).status_code == 401
    r = api.post("/api/agent/login", json={"email": "awa-mob@test.bf", "password": "unmotdepasse1"})
    assert r.status_code == 200 and r.json()["user"]["name"] == "Awa Mobile"
    h = {"Authorization": "Bearer " + r.json()["token"]}
    assert api.get("/api/agent/me").status_code == 401
    assert api.get("/api/agent/me", headers={"Authorization": "Bearer nimporte"}).status_code == 401
    assert api.get("/api/agent/options", headers=h).json()["price"] == 2000
    # le jeton d'un agent n'ouvre ni le site ni l'administration
    assert api.get("/admin/lots", headers=h).status_code == 303
    # un autre agent ne peut pas activer
    other = api.post("/api/agent/login", json={"email": "moussa-mob@test.bf", "password": "unmotdepasse1"}).json()["token"]
    ho = {"Authorization": "Bearer " + other}
    scan = f"https://qrapp.marikxgroup.com/s/{toks[0]}"
    assert api.get("/api/agent/stickers/lookup", params={"scan": scan}, headers=h).json()["state"] == "activable"
    assert api.get("/api/agent/stickers/lookup", params={"scan": scan}, headers=ho).json()["state"] == "autre_agent"
    assert api.get("/api/agent/stickers/lookup", params={"scan": "https://x/s/inconnuinconnu12"}, headers=h).json()["state"] == "inconnu"
    data = {"first_name": "Issa", "last_name": "Sawadogo", "phone": "70 66 00 01", "birth_date": "1990-05-14",
            "contact_name": ["Aminata"], "contact_relation": ["Épouse"], "contact_phone": ["71 00 00 01"],
            "consent": "on", "method": "especes"}
    assert api.post(f"/api/agent/stickers/{toks[0]}/activate", data=data, headers=ho).status_code == 409
    assert api.post(f"/api/agent/stickers/{toks[0]}/activate", data={**data, "consent": ""}, headers=h).status_code == 422
    files = {"photo": ("p.png", png_bytes(), "image/png")}
    r = api.post(f"/api/agent/stickers/{toks[0]}/activate", data=data, files=files, headers=h)
    assert r.status_code == 201 and re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", r.json()["access_code"])
    assert "Issa Sawadogo" in TestClient(app).get(f"/s/{toks[0]}").text
    assert api.post(f"/api/agent/stickers/{toks[0]}/activate", data={**data, "phone": "70 66 00 02"}, headers=h).status_code == 409
    assert api.get("/api/agent/stickers/lookup", params={"scan": scan}, headers=h).json()["state"] == "deja_active"
    # compte désactivé : le jeton cesse de fonctionner aussitôt
    tok = csrf_of(client.get("/admin/agents").text)
    client.post(f"/admin/agents/{awa_id}/statut", data={"csrf": tok})
    assert api.get("/api/agent/me", headers=h).status_code == 401
def test_agent_commission_stats_and_export(client):
    from app.db import SessionLocal
    from app.models import Sticker
    from sqlalchemy import select
    login(client)
    awa, awa_id = _make_agent(client, "Awa Commission", "awa-com@test.bf")
    tok = csrf_of(client.get("/admin/lots").text)
    lot = client.post("/admin/lots", data={"csrf": tok, "quantity": "2", "agent_id": str(awa_id)}).headers["location"]
    with SessionLocal() as db:
        toks = [s.token for s in db.scalars(select(Sticker).where(Sticker.batch_id == int(lot.rsplit('/', 1)[1])).order_by(Sticker.id))]
    for i, t in enumerate(toks):
        url = f"/agent/activer/{t}"
        assert awa.post(url, data=_activation_data(awa, url, f"70 77 00 0{i}")).status_code == 303
    page = client.get("/admin/statistiques?commission=500")
    assert page.status_code == 200 and "Awa Commission" in page.text
    assert "1 000 FCFA" in page.text  # 2 activations x 500
    detail = client.get(f"/admin/statistiques/{awa_id}?commission=500")
    assert detail.status_code == 200 and "Issa Sawadogo" in detail.text
    far = client.get("/admin/statistiques?du=2020-01-01&au=2020-01-31&commission=500")
    assert far.status_code == 200 and "0 FCFA" in far.text
    assert client.get("/admin/statistiques?du=pas-une-date&commission=abc").status_code == 200
    csv = client.get("/admin/export/activations.csv")
    assert csv.status_code == 200 and "Awa Commission" in csv.text and "VF-" in csv.text
    # réservé à l'administrateur
    assert awa.get("/admin/statistiques").status_code == 403
    assert awa.get("/admin/export/activations.csv").status_code == 403
def test_global_stock_view_admin_only(client):
    from app.db import SessionLocal
    from app.models import Sticker
    from sqlalchemy import select
    login(client)
    awa, awa_id = _make_agent(client, "Awa Globale", "awa-glob@test.bf")
    moussa, moussa_id = _make_agent(client, "Moussa Globale", "moussa-glob@test.bf")
    tok = csrf_of(client.get("/admin/lots").text)
    lots = {}
    for aid, qty in ((awa_id, "3"), (moussa_id, "2")):
        lots[aid] = client.post("/admin/lots", data={"csrf": tok, "quantity": qty, "agent_id": str(aid)}).headers["location"]
    with SessionLocal() as db:
        first = db.scalar(select(Sticker).where(Sticker.batch_id == int(lots[awa_id].rsplit('/', 1)[1])).order_by(Sticker.id))
        tk = first.token
    url = f"/agent/activer/{tk}"
    assert awa.post(url, data=_activation_data(awa, url, "70 88 00 01")).status_code == 303
    # administrateur : vue globale avec les deux agents et « Activé par »
    page = client.get("/agent/stock").text
    assert "Stock global" in page and "Awa Globale" in page and "Moussa Globale" in page
    assert "Activé par" in page and "Issa Sawadogo" in page
    # filtre par agent
    only = client.get(f"/agent/stock?agent={moussa_id}").text
    assert page.count("/agent/activer/") > only.count("/agent/activer/") == 2
    assert client.get("/agent/stock?agent=abc").status_code == 200  # filtre invalide ignoré
    # un agent ne voit que son stock et ne peut pas élargir avec ?agent=
    mine = awa.get(f"/agent/stock?agent={moussa_id}").text
    assert "Moussa Globale" not in mine and "Par agent" not in mine and "Mon stock" in mine
    assert mine.count("/agent/activer/") == 2  # 3 autocollants moins 1 activé
