#!/bin/sh
# Daily database backup for a Linux VM (counterpart of scripts/backup_db.ps1).
# Dumps the hosted Postgres in DATABASE_URL with a PostgreSQL 17 client, checks the dump is readable and holds the
# core tables, keeps the newest KEEP dumps. Run from cron, e.g.:
#   0 2 * * *  /opt/facial/scripts/backup_db.sh >> /var/log/facial-backup.log 2>&1
# Settings (environment or defaults): ENV_FILE=<repo>/.env  OUT_DIR=<repo>/backups/db  KEEP=14  IMAGE=postgres:17-alpine
set -eu

REPO="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$REPO/.env}"
OUT_DIR="${OUT_DIR:-$REPO/backups/db}"
KEEP="${KEEP:-14}"
IMAGE="${IMAGE:-postgres:17-alpine}"
LOG="$OUT_DIR/backup.log"

mkdir -p "$OUT_DIR"
log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG"; }
fail() { log "FAILED $*"; exit 1; }

[ -f "$ENV_FILE" ] || fail "env file $ENV_FILE not found"
# Read settings without sourcing the file (values may contain shell metacharacters).
env_value() { sed -n "s/^$1=//p" "$ENV_FILE" | head -n1 | sed -e "s/^['\"]//" -e "s/['\"]\$//"; }
URL="$(env_value DATABASE_URL)"

STAMP="$(date '+%Y%m%d-%H%M%S')"
NAME="facial-$STAMP.dump"
COMPOSE="docker compose -f $REPO/docker-compose.prod.yml --env-file $ENV_FILE"

if [ -n "$URL" ]; then
  # External PostgreSQL. pg_dump needs a session connection: pooler transaction port 6543 -> 5432, and no
  # driver-only query parameters.
  URL="$(printf '%s' "$URL" | sed -e 's#^postgresql+[a-z0-9_]*://#postgresql://#' -e 's#?.*$##' -e 's#:6543/#:5432/#')"
  export PGURL="$URL"
  docker run --rm --user 0 -e PGURL -v "$OUT_DIR:/out" "$IMAGE" sh -c "pg_dump \"\$PGURL\" -Fc --no-owner -f /out/$NAME" \
    || fail "pg_dump failed"
  list_toc() { docker run --rm -v "$OUT_DIR:/out" "$IMAGE" pg_restore --list "/out/$NAME"; }
else
  # Bundled database: dump from inside its own container (matching client version).
  $COMPOSE exec -T postgres pg_dump -U postgres -Fc --no-owner facial_ops > "$OUT_DIR/$NAME" \
    || { rm -f "$OUT_DIR/$NAME"; fail "pg_dump failed (is the bundled postgres container running?)"; }
  list_toc() { $COMPOSE exec -T postgres pg_restore --list < "$OUT_DIR/$NAME"; }
fi

SIZE="$(wc -c < "$OUT_DIR/$NAME")"
# A fresh install with few rows still dumps to well over 100 KB (schema); anything smaller is a failed dump.
[ "$SIZE" -ge 102400 ] || fail "dump suspiciously small ($SIZE bytes)"

TOC="$(list_toc)" || fail "pg_restore --list failed: dump unreadable"
for t in detections profiles embeddings alerts; do
  printf '%s\n' "$TOC" | grep -q "TABLE DATA public $t " || fail "dump is missing table data for $t"
done

log "OK $NAME $((SIZE / 1048576)) MB"

# Keep the newest $KEEP dumps.
ls -1t "$OUT_DIR"/facial-*.dump 2>/dev/null | tail -n +"$((KEEP + 1))" | while read -r old; do
  rm -f "$old" && log "pruned $(basename "$old")"
done
