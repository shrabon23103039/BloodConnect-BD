param(
    [string]$DemoPassword = ""
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path ".env")) {
    Write-Error "Missing .env file. Copy .env.example to .env and set DJANGO_SECRET_KEY and POSTGRES_PASSWORD first."
}

Write-Host "[1/5] Starting local Docker Compose services (db, redis, web)..."
docker compose up -d --build db redis web
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/5] Waiting for PostgreSQL and web service health..."
for ($i = 0; $i -lt 30; $i++) {
    $status = docker compose ps --format "{{.Service}}:{{.Health}}" | Out-String
    if ($status -match "db:healthy" -and $status -match "redis:healthy") {
        break
    }
    Start-Sleep -Seconds 2
}

Write-Host "[3/5] Applying Django database migrations..."
docker compose exec -T web python manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[4/5] Initializing Dhaka location hierarchy and 500 synthetic donors (local bcbd_dev only)..."
if ($DemoPassword) {
    docker compose exec -T web python manage.py seed_local_500_donors --confirm-local-demo --demo-password $DemoPassword
} else {
    docker compose exec -T web python manage.py seed_local_500_donors --confirm-local-demo
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$webPort = if ($env:WEB_PORT) { $env:WEB_PORT } else { "8000" }
Write-Host "[5/5] Verifying application readiness at http://127.0.0.1:${webPort}/health/ready/..."
$resp = Invoke-WebRequest -Uri "http://127.0.0.1:${webPort}/health/ready/" -UseBasicParsing -TimeoutSec 15
Write-Host "Health check HTTP $($resp.StatusCode) - Local BloodConnectBD is ready at http://127.0.0.1:${webPort}/"
