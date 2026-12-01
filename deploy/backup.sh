#!/bin/bash
# Sauvegarde quotidienne : base PostgreSQL + photos. Garde KEEP_DAYS jours.
set -euo pipefail
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p /backups
sleep 120   # laisse l'application créer ses tables avant la première sauvegarde
while true; do
  d="$(date +%Y-%m-%d_%H%M)"
  if PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -h db -U viim viim | gzip > "/backups/.viim-$d.tmp"; then
    mv "/backups/.viim-$d.tmp" "/backups/viim-$d.sql.gz"
    echo "[$(date -Is)] base sauvegardée : viim-$d.sql.gz"
  else
    rm -f "/backups/.viim-$d.tmp"; echo "[$(date -Is)] ECHEC de la sauvegarde de la base" >&2
  fi
  if [ -d /data/photos ]; then tar -czf "/backups/photos-$d.tar.gz" -C /data photos; fi
  find /backups -name 'viim-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
  find /backups -name 'photos-*.tar.gz' -mtime +"$KEEP_DAYS" -delete
  sleep 86400
done
