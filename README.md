# QR VIIM FAANGRÉ · plateforme v2

Enregistrement des clients et émission des autocollants QR pour casques (Avira Labs).

## Lancer en local

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export ADMIN_EMAIL=vous@exemple.com
export ADMIN_PASSWORD='un-mot-de-passe-long'
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- Équipe : http://127.0.0.1:8000/connexion
- Client : http://127.0.0.1:8000/client/connexion
- La base SQLite `viim.db` et les tables sont créées au démarrage.
- Le premier administrateur est créé seulement si aucun compte n'existe.
- Les autres comptes (un par agent) se créent dans Équipe.

## Parcours

1. L'agent saisit le client, ses contacts d'urgence (1 à 5) et vérifie avec lui.
2. L'agent encaisse 2 000 FCFA (espèces ou Mobile Money, avec référence).
3. Le QR code est généré, l'agent imprime l'autocollant et le reçu portant le code d'accès.
4. Le client modifie sa fiche sur `/client` avec son téléphone et son code d'accès.

Le code d'accès n'est affiché qu'une fois et n'est stocké que sous forme d'empreinte.

## Variables

| Nom | Rôle |
|---|---|
| `DATABASE_URL` | SQLite par défaut. PostgreSQL : `postgresql+psycopg://viim:viim@localhost:5432/viim` (`docker compose up -d`) |
| `SECRET_KEY` | Signature des cookies et des codes. Obligatoire en production. |
| `BASE_URL` | Adresse publique écrite dans les QR codes. Doit être joignable depuis un téléphone. |
| `ENV` | `production` active les cookies sécurisés et HSTS. |

## Tests

```bash
.venv/bin/python -m pytest -q
```

## Avant la mise en ligne

- Définir `SECRET_KEY`, `BASE_URL`, `ENV=production`.
- Mettre un proxy HTTPS (Caddy ou Nginx) devant l'application.
- Planifier une sauvegarde de la base.
- Les limites d'essais sont gardées en mémoire : lancer un seul processus.
- Changer `BASE_URL` après l'impression de QR codes casserait leurs liens : fixez le domaine avant d'imprimer.
