#!/usr/bin/env bash
# Génère .env.production avec des secrets aléatoires.
# Usage : scripts/make_env.sh <nom-de-domaine> <email-admin>
set -euo pipefail
[ $# -eq 2 ] || { echo "Usage : $0 <nom-de-domaine> <email-admin>"; exit 1; }
cd "$(dirname "$0")/.."
[ -e .env.production ] && { echo ".env.production existe déjà : rien n'a été modifié."; exit 1; }
rand() { python3 -c "import secrets; print(secrets.token_hex($1))"; }
ADMIN_PASSWORD="$(python3 -c "import secrets; print(secrets.token_urlsafe(18))")"
umask 077
cat > .env.production <<ENV
DOMAIN=$1
POSTGRES_PASSWORD=$(rand 20)
SECRET_KEY=$(rand 32)
ADMIN_EMAIL=$2
ADMIN_PASSWORD=$ADMIN_PASSWORD
BACKUP_KEEP_DAYS=14
COMMISSION_FCFA=0
EMERGENCY_NUMBER=18
ENV
echo "Fichier .env.production créé (droits 600)."
echo "Mot de passe administrateur initial : $ADMIN_PASSWORD"
echo "Notez-le maintenant, puis changez-le après la première connexion."
echo "NE PERDEZ JAMAIS SECRET_KEY : sans elle, les codes d'accès des clients ne fonctionnent plus."
