#!/bin/bash
# Runs on the APP server. Jenkins calls it over SSH (forced command) with ONE argument:
# the full git commit SHA to deploy. Nothing else can be run with the Jenkins key.
set -Eeuo pipefail

SHA="${SSH_ORIGINAL_COMMAND:-${1:-}}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "Refusing: expected a full 40-character commit SHA"; exit 1; }

REPO="${REPO:-/home/ubuntu/repo}"                       # read-only git clone of your GitHub repo
LIVE="${LIVE:-/home/ubuntu/watch_store_deployment}"     # the running site
STATE="${STATE:-/home/ubuntu/.deployed_sha}"
BACKUPS="${BACKUPS:-/home/ubuntu/db-backups}"
LOCK="${LOCK:-/home/ubuntu/.deploy.lock}"
HEALTH_TRIES="${HEALTH_TRIES:-40}"
HEALTH_SLEEP="${HEALTH_SLEEP:-5}"

exec 9>"$LOCK"
flock -n 9 || { echo "Another deploy is already running"; exit 1; }

echo ">> Fetching GitHub"
git -C "$REPO" fetch --prune origin
git -C "$REPO" merge-base --is-ancestor "$SHA" origin/main \
  || { echo "Refusing: $SHA is not on origin/main"; exit 1; }

PREV="$(cat "$STATE" 2>/dev/null || true)"

# one-time safety copy of the code as it was before the pipeline existed
if [ ! -f "$STATE" ] && [ ! -f "$(dirname "$STATE")/pre-pipeline-code.tgz" ]; then
  tar czf "$(dirname "$STATE")/pre-pipeline-code.tgz" -C "$LIVE" --exclude=media --exclude=config .
fi

echo ">> Backing up the database"
mkdir -p "$BACKUPS"
cd "$LIVE"
BK="$BACKUPS/pre-deploy-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | gzip > "$BK"
[ "$(stat -c%s "$BK")" -gt 1000 ] || { echo "Backup looks empty - stopping before any change"; rm -f "$BK"; exit 1; }
ls -1t "$BACKUPS" | tail -n +8 | while read -r old; do rm -f "$BACKUPS/$old"; done   # keep the 7 newest

sync_and_start() {
  local target="$1"
  git -C "$REPO" checkout --force --detach "$target"
  # copy code; never touch secrets, uploads, the domain setting or databases
  rsync -a --delete \
    --exclude '.git/' --exclude '.github/' --exclude 'Jenkinsfile' --exclude 'ops/' \
    --exclude 'config/' --exclude 'media/' --exclude '.env' --exclude 'db.sqlite3*' \
    "$REPO"/ "$LIVE"/
  cd "$LIVE"
  docker compose up -d --build
  local i
  for i in $(seq 1 "$HEALTH_TRIES"); do
    if docker compose exec -T web python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/admin/login/')" >/dev/null 2>&1; then
      return 0
    fi
    sleep "$HEALTH_SLEEP"
  done
  return 1
}

echo ">> Deploying $SHA (previous: ${PREV:-none})"
if sync_and_start "$SHA"; then
  echo "$SHA" > "$STATE"
  echo ">> Deployed and healthy: $SHA"
  docker image prune -f >/dev/null 2>&1 || true
  exit 0
fi

echo "!! Site did not become healthy."
cd "$LIVE" && docker compose logs --tail=40 web || true
if [ -n "$PREV" ]; then
  echo ">> Rolling back to $PREV"
  if sync_and_start "$PREV"; then
    echo ">> Rolled back to $PREV. The new version was NOT kept."
  else
    echo "!! Rollback also failed. Database backup: $BK"
  fi
else
  echo "!! No previous deploy recorded. Database backup: $BK"
fi
exit 1
