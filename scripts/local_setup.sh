#!/usr/bin/env sh
set -eu

if [ ! -f ".env" ]; then
  echo "Missing .env file. Copy .env.example to .env and set DJANGO_SECRET_KEY and POSTGRES_PASSWORD first." >&2
  exit 1
fi

echo "[1/5] Starting local Docker Compose services (db, redis, web)..."
docker compose up -d --build db redis web

echo "[2/5] Waiting for PostgreSQL and Redis health..."
i=0
while [ "$i" -lt 30 ]; do
  if docker compose exec -T db pg_isready -U "${POSTGRES_USER:-bcbd_dev}" -d "${POSTGRES_DB:-bcbd_dev}" >/dev/null 2>&1; then
    break
  fi
  i=$((i + 1))
  sleep 2
done

echo "[3/5] Applying Django database migrations..."
docker compose exec -T web python manage.py migrate --noinput

echo "[4/5] Initializing Dhaka location hierarchy and 500 synthetic donors (local bcbd_dev only)..."
if [ -n "${BLOODCONNECT_LOCAL_DEMO_PASSWORD:-}" ]; then
  docker compose exec -T -e BLOODCONNECT_LOCAL_DEMO_PASSWORD="$BLOODCONNECT_LOCAL_DEMO_PASSWORD" web python manage.py seed_local_500_donors --confirm-local-demo
else
  docker compose exec -T web python manage.py seed_local_500_donors --confirm-local-demo
fi

echo "[5/5] Verifying application readiness at http://127.0.0.1:8000/health/ready/..."
docker compose exec -T web python -c "import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8000/health/ready/', timeout=15); print('Health check HTTP', r.status)"
echo "Local BloodConnectBD is ready at http://127.0.0.1:8000/"
