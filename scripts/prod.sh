#!/usr/bin/env bash
# Raccourci : scripts/prod.sh up -d --build | logs -f app | ps | down ...
cd "$(dirname "$0")/.."
exec docker compose --env-file .env.production -f docker-compose.prod.yml "$@"
