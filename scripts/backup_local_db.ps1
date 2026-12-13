param(
    [string]$Service = "db",
    [string]$Database = $(if ($env:POSTGRES_DB) { $env:POSTGRES_DB } else { "bcbd_dev" }),
    [string]$User = $(if ($env:POSTGRES_USER) { $env:POSTGRES_USER } else { "bcbd_dev" }),
    [string]$BackupDir = "backups",
    [int]$RetainCount = 7
)

$ErrorActionPreference = "Stop"

if ($RetainCount -lt 1) {
    throw "RetainCount must be at least 1."
}

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$backupPath = Join-Path $BackupDir ("{0}_{1}.dump" -f $Database, $timestamp)

if (Test-Path $backupPath) {
    throw "Refusing to overwrite existing backup file: $backupPath"
}

Write-Host "Creating custom-format PostgreSQL backup: $backupPath"
$containerTmp = "/tmp/bcbd_backup_$timestamp.dump"
try {
    docker compose exec -T $Service pg_dump -U $User -d $Database -Fc --no-owner --no-acl -f $containerTmp
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump failed with exit code $LASTEXITCODE"
    }
    docker compose cp "${Service}:$containerTmp" $backupPath
    if ($LASTEXITCODE -ne 0) {
        if (Test-Path $backupPath) { Remove-Item $backupPath -Force }
        throw "docker compose cp failed with exit code $LASTEXITCODE"
    }
}
finally {
    docker compose exec -T $Service rm -f $containerTmp | Out-Null
}

$fileInfo = Get-Item $backupPath
if ($fileInfo.Length -le 0) {
    Remove-Item $backupPath -Force
    throw "Backup verification failed: generated file is empty."
}

Write-Host ("Backup created: {0} ({1} bytes)" -f $fileInfo.FullName, $fileInfo.Length)

$pattern = "{0}_*.dump" -f $Database
$oldBackups = Get-ChildItem -Path $BackupDir -Filter $pattern |
    Sort-Object LastWriteTime -Descending |
    Select-Object -Skip $RetainCount

foreach ($item in $oldBackups) {
    Remove-Item $item.FullName -Force
    Write-Host ("Pruned expired backup: {0}" -f $item.Name)
}
