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

    # page de scan : réservée aux sapeurs-pompiers connectés
    pub = _firefighter(client, email="pompier-main@test.bf")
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
    fire = _firefighter(client, email="pompier-photo@test.bf")
    scan = fire.get(f"/s/{token}").text
    assert f"/s/{token}/photo" in scan and "B1234567" not in scan and "•••••567" in scan
    assert TestClient(app, follow_redirects=False).get(f"/s/{token}/photo").status_code == 404  # visiteur : pas de photo
    pp = fire.get(f"/s/{token}/photo")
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
def _firefighter(admin, name="Capitaine Test", email="pompier-test@test.bf"):
    """Compte sapeur-pompier (créé par l'administrateur) déjà connecté."""
    tok = csrf_of(admin.get("/admin/agents").text)
    admin.post("/admin/agents", data={"csrf": tok, "name": name, "email": email, "password": "unmotdepasse1",
                                      "point_of_sale": "Caserne centrale", "role": "pompier"})
    c = TestClient(app, follow_redirects=False)
    assert login(c, email, "unmotdepasse1").status_code == 303
    return c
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
    assert "Activés" in stock_page and "Mon stock" in stock_page
    assert "Issa Sawadogo" in awa.get("/agent/stock?onglet=actives").text
    scan = _firefighter(client, email="pompier-lot@test.bf").get(f"/s/{toks[0]}")
    assert "Issa Sawadogo" in scan.text and "Aminata" in scan.text
    assert "Issa" not in anon.get(f"/s/{toks[0]}").text  # un visiteur ne voit rien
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
    assert "Issa Sawadogo" in _firefighter(client, email="pompier-mob@test.bf").get(f"/s/{toks[0]}").text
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
    from app import config
    config.COMMISSION_FCFA = 500
    page = client.get("/admin/statistiques?commission=9999")  # le paramètre n'a plus d'effet
    assert page.status_code == 200 and "Awa Commission" in page.text
    assert "1 000 FCFA" in page.text and 'name="commission"' not in page.text  # 2 activations x 500, tarif non modifiable
    detail = client.get(f"/admin/statistiques/{awa_id}")
    assert detail.status_code == 200 and "Issa Sawadogo" in detail.text
    far = client.get("/admin/statistiques?du=2020-01-01&au=2020-01-31")
    assert far.status_code == 200 and "0 FCFA" in far.text
    assert client.get("/admin/statistiques?du=pas-une-date").status_code == 200
    csv = client.get("/admin/export/activations.csv")
    assert csv.status_code == 200 and "Awa Commission" in csv.text and "VF-" in csv.text
    # réservé à l'administrateur
    config.COMMISSION_FCFA = 0
    assert "Aucune commission n'est définie" in client.get("/admin/statistiques").text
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
    assert "Activé par" in client.get("/agent/stock?onglet=actives").text
    assert "Issa Sawadogo" in client.get("/agent/stock?onglet=actives").text and "Issa Sawadogo" not in page
    # filtre par agent
    only = client.get(f"/agent/stock?agent={moussa_id}").text
    assert page.count("/agent/activer/") > only.count("/agent/activer/") == 2
    assert client.get("/agent/stock?agent=abc").status_code == 200  # filtre invalide ignoré
    # un agent ne voit que son stock et ne peut pas élargir avec ?agent=
    mine = awa.get(f"/agent/stock?agent={moussa_id}").text
    assert "Moussa Globale" not in mine and "Par agent" not in mine and "Mon stock" in mine
    assert mine.count("/agent/activer/") == 2  # 3 autocollants moins 1 activé
def test_stock_tabs_and_pagination(client):
    login(client)
    _, agent_id = _make_agent(client, "Awa Pages", "awa-pages@test.bf")
    tok = csrf_of(client.get("/admin/lots").text)
    client.post("/admin/lots", data={"csrf": tok, "quantity": "60", "agent_id": str(agent_id)})
    p1 = client.get(f"/agent/stock?agent={agent_id}").text
    assert p1.count("/agent/activer/") == 25 and "1 à 25 sur 60" in p1
    p3 = client.get(f"/agent/stock?agent={agent_id}&page=3").text
    assert p3.count("/agent/activer/") == 10 and "51 à 60 sur 60" in p3
    assert client.get(f"/agent/stock?agent={agent_id}&page=999").text.count("/agent/activer/") == 10  # page bornée
    assert client.get("/agent/stock?page=-4&onglet=nimporte").status_code == 200
    assert "Aucun autocollant activé" in client.get(f"/agent/stock?agent={agent_id}&onglet=actives").text
def test_scan_journal_date_filter_pagination_and_export(client):
    from datetime import datetime, timedelta
    from app.db import SessionLocal
    from app.models import ScanLog, Sticker
    from sqlalchemy import select
    login(client)
    customer_form(client, phone="66 00 00 77")
    total_of = lambda url: int(re.search(r"<b>(\d+)</b><span>Scans</span>", client.get(url).text).group(1))
    today = datetime.utcnow().date().isoformat()
    before_all, before_today = total_of("/admin/scans"), total_of(f"/admin/scans?du={today}&au={today}")
    with SessionLocal() as db:
        st = db.scalar(select(Sticker).order_by(Sticker.id.desc()))
        now_ = datetime.utcnow()
        for days_ago in [0] * 3 + [400] * 55:  # 3 scans d'aujourd'hui, 55 très anciens
            db.add(ScanLog(sticker_id=st.id, result="ok", at=now_ - timedelta(days=days_ago)))
        db.commit()
    total = before_all + 58
    assert total_of("/admin/scans") == total
    assert f"1 à 50 sur {total}" in client.get("/admin/scans").text
    assert f"51 à {min(100, total)} sur {total}" in client.get("/admin/scans?page=2").text
    assert total_of(f"/admin/scans?du={today}&au={today}") == before_today + 3
    assert total_of(f"/admin/scans?du={today}") == before_today + 3  # période ouverte à droite
    old = (now_ - timedelta(days=401)).date().isoformat()
    older = (now_ - timedelta(days=399)).date().isoformat()
    assert total_of(f"/admin/scans?du={old}&au={older}") == 55
    assert total_of(f"/admin/scans?du={older}&au={old}") == 55  # dates inversées : corrigées
    assert "Aucun scan sur cette période" in client.get("/admin/scans?du=2001-01-01&au=2001-01-31").text
    assert client.get("/admin/scans?du=nimporte&au=quoi&page=-3").status_code == 200  # dates invalides ignorées
    lines = lambda url: len(client.get(url).text.strip().splitlines())
    assert lines(f"/admin/export/scans.csv?du={old}&au={older}") == 1 + 55  # en-tête + 55 scans
    assert lines("/admin/export/scans.csv") == 1 + total
def test_clients_pagination_and_search(client):
    login(client)
    from app.db import SessionLocal
    from app.models import Customer, Sticker
    from app.security import new_token
    with SessionLocal() as db:
        for i in range(60):
            c = Customer(first_name="Pagine", last_name=f"Numero{i:02d}", phone=f"+22655{i:06d}")
            c.stickers.append(Sticker(token=new_token(), status="active"))
            db.add(c)
        db.commit()
    first = client.get("/agent/clients?q=Pagine").text
    assert "60 résultats" in first and "1 à 25 sur 60" in first and first.count("Numero") == 25
    assert "Numero59" in first and "Numero35" in first and "Numero34" not in first  # plus récents d'abord
    p3 = client.get("/agent/clients?q=Pagine&page=3").text
    assert "51 à 60 sur 60" in p3 and p3.count("Numero") == 10 and "q=Pagine&amp;page=2" in p3  # recherche conservée
    assert client.get("/agent/clients?q=Pagine&page=999").text.count("Numero") == 10  # page bornée
    assert client.get("/agent/clients?page=-5").status_code == 200
    assert "Numero07" in client.get("/agent/clients?q=Numero07").text
    assert "Aucun client trouvé" in client.get("/agent/clients?q=zzzintrouvable").text
def test_agent_statistics_global_and_per_agent(client):
    from app.db import SessionLocal
    from app.models import Sticker
    from sqlalchemy import select
    login(client)
    awa, awa_id = _make_agent(client, "Awa Stats", "awa-stats@test.bf")
    _, mou_id = _make_agent(client, "Moussa Stats", "moussa-stats@test.bf")
    tok = csrf_of(client.get("/admin/lots").text)
    lot = client.post("/admin/lots", data={"csrf": tok, "quantity": "3", "agent_id": str(awa_id)}).headers["location"]
    with SessionLocal() as db:
        toks = [s.token for s in db.scalars(select(Sticker).where(Sticker.batch_id == int(lot.rsplit('/', 1)[1])).order_by(Sticker.id))]
    for i, t in enumerate(toks[:2]):
        url = f"/agent/activer/{t}"
        assert awa.post(url, data=_activation_data(awa, url, f"70 99 00 0{i}")).status_code == 303
    page = client.get("/admin/stats-agents")
    assert page.status_code == 200 and "Tous les agents" in page.text
    assert "Awa Stats" in page.text and "Moussa Stats" in page.text      # classement : actif et sans activation
    assert "Classement des agents" in page.text and "Stock des lots" in page.text
    one = client.get(f"/admin/stats-agents?agent={awa_id}").text
    assert "Awa Stats · du" in one and re.search(r"classé \d+(er|e) sur \d+", one)
    assert "des autocollants remis sont activés" in one and "2 sur 3" in one                    # 2 activés sur 3 remis
    none = client.get(f"/admin/stats-agents?agent={mou_id}").text
    assert "Aucune activation sur cette période" in none
    old = client.get("/admin/stats-agents?du=2001-01-01&au=2001-12-31")                         # regroupé par mois
    assert old.status_code == 200 and "par mois" in old.text
    assert client.get("/admin/stats-agents?du=zzz&au=yyy&agent=abc").status_code == 200       # entrées invalides ignorées
    assert client.get("/admin/stats-agents?agent=999999").status_code == 200
    assert awa.get("/admin/stats-agents").status_code == 403                                  # réservé à l'administrateur
def test_agent_statistics_counts_active_days_correctly(client):
    from datetime import datetime, timedelta
    from app.db import SessionLocal
    from app.models import Customer, Payment
    login(client)
    _, aid = _make_agent(client, "Awa Jours", "awa-jours@test.bf")
    base = datetime(2031, 3, 10, 9, 30)
    with SessionLocal() as db:
        for i, day in enumerate([0, 0, 2, 5]):  # 4 activations sur 3 jours différents
            c = Customer(first_name="J", last_name=str(i), phone=f"+226711000{i:02d}", created_by=aid)
            c.payments.append(Payment(amount=2000, method="especes", agent_id=aid, created_at=base + timedelta(days=day, hours=i)))
            db.add(c)
        db.commit()
    page = client.get(f"/admin/stats-agents?agent={aid}&du=2031-03-01&au=2031-03-31").text
    assert "actif 3 j sur 31" in page
    assert "<b>4</b><span>Activations" in page
def test_stock_disabled_tab_lists_deactivated_stickers(client):
    from app.db import SessionLocal
    from app.models import Customer, Sticker
    from sqlalchemy import select
    login(client)
    awa, awa_id = _make_agent(client, "Awa Désactive", "awa-off@test.bf")
    tok = csrf_of(client.get("/admin/lots").text)
    lot = client.post("/admin/lots", data={"csrf": tok, "quantity": "2", "agent_id": str(awa_id)}).headers["location"]
    with SessionLocal() as db:
        toks = [s.token for s in db.scalars(select(Sticker).where(Sticker.batch_id == int(lot.rsplit('/', 1)[1])).order_by(Sticker.id))]
    url = f"/agent/activer/{toks[0]}"
    resp = awa.post(url, data={**_activation_data(awa, url, "70 31 00 01"), "first_name": "Désactivé", "last_name": "DuLot"})
    cid = int(re.search(r"/clients/(\d+)/remise", resp.headers["location"]).group(1))
    # un client de l'ancien parcours (autocollant hors lot), désactivé aussi
    customer_form(client, phone="70 31 00 02", first_name="Désactivé", last_name="HorsLot")
    with SessionLocal() as db:
        old_cid = db.scalar(select(Customer.id).where(Customer.phone == "+22670310002"))
    page = client.get("/agent/stock?onglet=desactives").text
    assert "DuLot" not in page and "HorsLot" not in page  # rien n'est encore désactivé
    # désactivations : l'agent désactive celui de son lot, l'administrateur l'autre
    awa.post(f"/agent/clients/{cid}/statut", data={"csrf": csrf_of(awa.get(f"/agent/clients/{cid}").text)})
    client.post(f"/agent/clients/{old_cid}/statut", data={"csrf": csrf_of(client.get(f"/agent/clients/{old_cid}").text)})
    page = client.get("/agent/stock?onglet=desactives").text
    assert "DuLot" in page and "HorsLot" in page and "Hors lot" in page and "Désactivé</span>" in page
    # date et auteur de chaque désactivation sont enregistrés
    assert "Awa Désactive" in page and "Administrateur" in page and "Avant l'historique" not in page
    from app.models import StickerEvent
    with SessionLocal() as db:
        events = list(db.scalars(select(StickerEvent).order_by(StickerEvent.id)))
    assert [e.action for e in events[-2:]] == ["disabled", "disabled"] and all(e.at for e in events[-2:])
    assert re.search(r"Désactivés <span class=\"count\">\d+</span>", page)
    # filtré sur un agent : seulement les siens
    only = client.get(f"/agent/stock?onglet=desactives&agent={awa_id}").text
    assert "DuLot" in only and "HorsLot" not in only
    # l'agent ne voit que ses propres désactivés
    mine = awa.get("/agent/stock?onglet=desactives").text
    assert "DuLot" in mine and "HorsLot" not in mine
    # le désactivé n'est plus lisible au scan
    assert "désactivé" in TestClient(app).get(f"/s/{toks[0]}").text.lower()
    assert "Aucun autocollant désactivé" in client.get(f"/agent/stock?onglet=desactives&agent={awa_id + 999}").text
def test_sticker_history_client_toggle_and_reactivation(client):
    from app.db import SessionLocal
    from app.models import Customer, Sticker, StickerEvent
    from sqlalchemy import select
    login(client)
    customer_form(client, phone="70 32 00 01", first_name="Historique", last_name="Client")
    with SessionLocal() as db:
        cust = db.scalar(select(Customer).where(Customer.phone == "+22670320001"))
        cid, sid = cust.id, cust.sticker.id
    # le client désactive lui-même son autocollant depuis son espace (code d'accès régénéré par l'agent)
    code = re.search(r'class="code">([^<]+)<', client.post(f"/agent/clients/{cid}/code", data={"csrf": csrf_of(client.get(f"/agent/clients/{cid}").text)}, follow_redirects=True).text).group(1)
    me = TestClient(app, follow_redirects=False)
    assert me.post("/client/connexion", data={"phone": "70 32 00 01", "code": code}).status_code == 303
    assert me.post("/client/statut", data={"csrf": csrf_of(me.get("/client").text)}).status_code == 303
    page = client.get("/agent/stock?onglet=desactives").text
    assert "Historique Client" in page and "Le client" in page
    # réactivation par l'administrateur : l'autocollant sort de l'onglet, l'historique reste
    client.post(f"/agent/clients/{cid}/statut", data={"csrf": csrf_of(client.get(f"/agent/clients/{cid}").text)})
    assert "Historique Client" not in client.get("/agent/stock?onglet=desactives").text
    with SessionLocal() as db:
        ev = list(db.scalars(select(StickerEvent).where(StickerEvent.sticker_id == sid).order_by(StickerEvent.id)))
        assert db.get(Sticker, sid).status == "active"
    assert [(e.action, e.by_client) for e in ev] == [("disabled", True), ("enabled", False)]
    assert ev[0].user_id is None and ev[1].user_id is not None
    # suppression du client : l'historique disparaît avec lui, sans erreur
    assert client.post(f"/agent/clients/{cid}/supprimer", data={"csrf": csrf_of(client.get(f"/agent/clients/{cid}").text)}).status_code == 303
def test_scan_restricted_to_firefighters(client):
    from app.db import SessionLocal
    from app.models import ScanLog, Sticker, User
    from sqlalchemy import select
    login(client)
    customer_form(client, phone="70 41 00 01", first_name="Protégé", last_name="Secret")
    with SessionLocal() as db:
        token = db.scalar(select(Sticker).order_by(Sticker.id.desc())).token
    anon = TestClient(app, follow_redirects=False)
    fire = _firefighter(client, "Sergent Kaboré", "sergent-kabore@test.bf")
    agent, _ = _make_agent(client, "Awa Scan", "awa-scan@test.bf")
    # visiteur : page « réservée », appel du 18, aucune donnée, aucune photo
    page = anon.get(f"/s/{token}")
    assert page.status_code == 200 and "réservées aux secours" in page.text and "tel:18" in page.text
    assert "Protégé" not in page.text and "tel:+226" not in page.text and "/photo" not in page.text
    assert f"/connexion?next=/s/{token}" in page.text
    # le pompier connecté voit la fiche complète
    card = fire.get(f"/s/{token}").text
    assert "Protégé Secret" in card and "tel:+22671000001" in card
    # agent et administrateur peuvent aussi la consulter (test après activation)
    assert "Protégé Secret" in agent.get(f"/s/{token}").text and "Protégé Secret" in client.get(f"/s/{token}").text
    # un pompier n'accède ni à l'espace agent, ni à l'administration, ni à l'application mobile
    for url in ("/agent", "/agent/clients", "/agent/stock", "/admin", "/admin/scans", "/admin/stats-agents"):
        assert fire.get(url).status_code in (403, 303), url
    assert fire.get("/agent").status_code == 403 and fire.get("/admin").status_code == 403
    # ... sauf à l'application mobile en lecture seule : fiche d'urgence, jamais l'activation
    api = TestClient(app)
    r = api.post("/api/agent/login", json={"email": "sergent-kabore@test.bf", "password": "unmotdepasse1"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "pompier"
    h = {"Authorization": "Bearer " + r.json()["token"]}
    assert api.get("/api/agent/me", headers=h).status_code == 200
    assert api.get("/api/agent/options", headers=h).status_code == 403
    assert api.get("/api/agent/stickers/lookup", params={"scan": token}, headers=h).status_code == 403
    assert api.get("/api/agent/emergency", params={"scan": token}).status_code == 401
    card_json = api.get("/api/agent/emergency", params={"scan": f"https://x/s/{token}"}, headers=h).json()
    assert card_json["state"] == "ok" and card_json["full_name"] == "Protégé Secret" and card_json["contacts"]
    assert api.get("/api/agent/emergency", params={"scan": "https://x/s/inconnuinconnu12"}, headers=h).json()["state"] == "inconnu"
    # un agent ne peut pas lire une fiche d'urgence par l'API
    ag = api.post("/api/agent/login", json={"email": "awa-scan@test.bf", "password": "unmotdepasse1"}).json()["token"]
    assert api.get("/api/agent/emergency", params={"scan": token}, headers={"Authorization": f"Bearer {ag}"}).status_code == 403
    assert fire.get("/pompier").status_code == 200 and "Sergent Kaboré" in fire.get("/pompier").text
    # la connexion d'un pompier mène à son espace, pas à l'espace agent
    other = TestClient(app, follow_redirects=False)
    r = other.post("/connexion", data={"email": "sergent-kabore@test.bf", "password": "unmotdepasse1", "next": "/agent"})
    assert r.headers["location"] == "/pompier"
    r = other.post("/connexion", data={"email": "sergent-kabore@test.bf", "password": "unmotdepasse1", "next": f"/s/{token}"})
    assert r.headers["location"] == f"/s/{token}"
    # compte désactivé : plus de fiche
    uid = re.search(r"/admin/agents/(\d+)/statut", client.get("/admin/agents").text.split("sergent-kabore@test.bf")[-1]).group(1)
    client.post(f"/admin/agents/{uid}/statut", data={"csrf": csrf_of(client.get("/admin/agents").text)})
    assert "Protégé" not in fire.get(f"/s/{token}").text
    # traces : refus du visiteur et consultations nominatives
    with SessionLocal() as db:
        logs = list(db.scalars(select(ScanLog).join(Sticker).where(Sticker.token == token).order_by(ScanLog.id)))
        who = {l.user.name if l.user else None for l in logs if l.result == "ok"}
    assert [l.result for l in logs].count("restricted") >= 2 and "Sergent Kaboré" in who and "Awa Scan" in who
    journal = client.get("/admin/scans").text
    assert "Sergent Kaboré" in journal and "Visiteur non autorisé" in journal and "Accès refusé" in journal
    assert "Sergent Kaboré" in client.get("/admin/export/scans.csv").text
    # un pompier ne peut pas recevoir de lot d'autocollants
    tok = csrf_of(client.get("/admin/lots").text)
    assert client.post("/admin/lots", data={"csrf": tok, "quantity": "2", "agent_id": uid}).status_code == 422
