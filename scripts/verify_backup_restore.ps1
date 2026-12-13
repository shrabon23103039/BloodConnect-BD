param(
    [Parameter(Mandatory = $true)]
    [string]$BackupFile,
    [string]$Service = "db",
    [string]$User = $(if ($env:POSTGRES_USER) { $env:POSTGRES_USER } else { "bcbd_dev" }),
    [string]$TempDatabase = "bcbd_restore_verify"
)

$ErrorActionPreference = "Stop"

if ($TempDatabase -eq "bcbd_dev" -or $TempDatabase -eq "postgres") {
    throw "Refusing to use protected database name '$TempDatabase' for restore verification."
}

if (-not (Test-Path $BackupFile)) {
    throw "Backup file not found: $BackupFile"
}
if ((Get-Item $BackupFile).Length -le 0) {
    throw "Backup file is empty: $BackupFile"
}

$containerTmp = "/tmp/bcbd_restore_verify.dump"
try {
    docker compose exec -T $Service psql -U $User -d postgres -c "DROP DATABASE IF EXISTS $TempDatabase;" | Out-Null
    docker compose exec -T $Service psql -U $User -d postgres -c "CREATE DATABASE $TempDatabase;" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to create temporary verification database." }

    docker compose cp $BackupFile "${Service}:$containerTmp"
    if ($LASTEXITCODE -ne 0) { throw "docker compose cp failed with exit code $LASTEXITCODE" }

    docker compose exec -T $Service pg_restore -U $User -d $TempDatabase --no-owner --no-acl $containerTmp
    if ($LASTEXITCODE -ne 0) { throw "pg_restore failed with exit code $LASTEXITCODE" }

    $tableCount = docker compose exec -T $Service psql -U $User -d $TempDatabase -t -A -c `
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public';"
    if ($LASTEXITCODE -ne 0) { throw "Failed to query restored tables." }

    $migrationCount = docker compose exec -T $Service psql -U $User -d $TempDatabase -t -A -c `
        "SELECT COUNT(*) FROM django_migrations;"
    if ($LASTEXITCODE -ne 0) { throw "Failed to query django_migrations in restored database." }

    Write-Host ("Restore verification passed: {0} public tables, {1} migrations." -f $tableCount.Trim(), $migrationCount.Trim())
}
finally {
    docker compose exec -T $Service rm -f $containerTmp | Out-Null
    docker compose exec -T $Service psql -U $User -d postgres -c "DROP DATABASE IF EXISTS $TempDatabase;" | Out-Null
}
