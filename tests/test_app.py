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
    uid = re.search(r"/admin/agents/(\d+)/statut", client.get("/admin/agents").text.split("awa@test.bf")[1]).group(1)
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
