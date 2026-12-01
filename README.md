# QR VIIM FAANGRÉ · plateforme v2

Enregistrement des clients et émission des autocollants QR pour casques (Avira Labs).

## Lancer en local (PostgreSQL)

```bash
docker compose up -d                       # PostgreSQL 16 sur 127.0.0.1:5432
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # puis adapter si besoin
export ADMIN_EMAIL=vous@exemple.com        # utilisé seulement si la base n'a aucun compte
export ADMIN_PASSWORD='un-mot-de-passe-long'
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- Équipe : http://127.0.0.1:8000/connexion
- Client : http://127.0.0.1:8000/client/connexion
- Les tables sont créées au démarrage et les colonnes ajoutées automatiquement aux bases existantes.
- Sans `DATABASE_URL`, l'application utilise un fichier SQLite `viim.db` (pratique pour un essai rapide).
- Le fichier `.env` est lu au démarrage. Les variables déjà définies dans le terminal ont priorité.

### Reprendre les données d'une base SQLite

```bash
.venv/bin/python scripts/sqlite_to_postgres.py viim.db
```
La base PostgreSQL cible doit être vide. Le fichier SQLite n'est pas modifié.

### Sauvegarde et restauration

```bash
docker compose exec -T db pg_dump -U viim viim > backups/viim-$(date +%F).sql
docker compose exec -T db psql -U viim viim < backups/viim-2026-01-01.sql   # restauration dans une base vide
```
Pensez aussi à sauvegarder le dossier `data/photos/`.

## Parcours

1. L'agent saisit le client, ses contacts d'urgence (1 à 5) et vérifie avec lui.
2. L'agent encaisse 2 000 FCFA (espèces ou Mobile Money, avec référence).
3. Le QR code est généré, l'agent imprime l'autocollant et le reçu portant le code d'accès.
4. Le client modifie sa fiche sur `/client` avec son téléphone et son code d'accès.

Le code d'accès n'est affiché qu'une fois et n'est stocké que sous forme d'empreinte.

## Variables

| Nom | Rôle |
|---|---|
| `DATABASE_URL` | `postgresql+psycopg://viim:viim@localhost:5432/viim` avec `docker compose`. SQLite si absent. |
| `SECRET_KEY` | Signature des cookies et des codes d'accès. Obligatoire en production. **Ne la changez plus après avoir enregistré de vrais clients** : les codes d'accès déjà remis cesseraient de fonctionner. |
| `BASE_URL` | Adresse publique écrite dans les QR codes. Doit être joignable depuis un téléphone. |
| `ENV` | `production` active les cookies sécurisés et HSTS. |

## Tests

```bash
.venv/bin/python -m pytest -q                      # SQLite temporaire
docker compose exec -T db psql -U viim -d postgres -c "CREATE DATABASE viim_test"   # une seule fois
TEST_DATABASE_URL=postgresql+psycopg://viim:viim@localhost:5432/viim_test .venv/bin/python -m pytest -q
```
Les tests vident leur base : ils refusent de tourner sur une base PostgreSQL dont le nom ne finit pas par `_test`.

## Mise en ligne

Voir [DEPLOY.md](DEPLOY.md) : Docker Compose (application, PostgreSQL, HTTPS via le Traefik partagé du VPS, sauvegardes quotidiennes).

```bash
scripts/make_env.sh viim.exemple.com vous@exemple.com
scripts/prod.sh up -d --build
```
