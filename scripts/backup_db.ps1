# Daily database backup (runs on PC A). Dumps the backend's real database (Supabase) with a PostgreSQL 17 client,
# verifies the dump is readable, and keeps the newest $Keep dumps in D:\facial\backups\db.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File D:\facial\scripts\backup_db.ps1
param(
    [string]$OutDir = 'D:\facial\backups\db',
    [int]$Keep = 14,
    [string]$Image = 'postgres:17-alpine'
)

$ErrorActionPreference = 'Stop'
$log = Join-Path $OutDir 'backup.log'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Write-Log([string]$msg) {
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Add-Content -Path $log -Value $line
    Write-Output $line
}

# Docker Desktop's default credential helper fails in non-interactive sessions; use the anonymous config if present.
$anon = Join-Path $env:USERPROFILE '.docker-ssh'
if (Test-Path $anon) {
    $env:DOCKER_CONFIG = $anon
    $env:PATH = (Join-Path $anon 'bin') + ';' + $env:PATH
}

try {
    $url = (docker exec facial_backend printenv DATABASE_URL).Trim()
    if (-not $url) { throw 'DATABASE_URL is empty in facial_backend' }
    # pg_dump needs a session connection: pooler transaction port 6543 -> 5432, and no driver-only query params.
    $url = $url -replace '^postgresql\+\w+://', 'postgresql://'
    $url = $url -replace '\?.*$', ''
    $url = $url -replace ':6543/', ':5432/'

    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $name = "facial-$stamp.dump"
    $env:PGURL = $url

    # Built first: PowerShell 5.1 would pass a '+' as a separate argument, and strips inner double quotes.
    $dumpCmd = 'pg_dump $PGURL -Fc --no-owner -f /out/' + $name
    docker run --rm --user 0 -e PGURL -v "${OutDir}:/out" $Image sh -c $dumpCmd
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed (exit $LASTEXITCODE)" }

    $file = Join-Path $OutDir $name
    $size = (Get-Item $file).Length
    if ($size -lt 1MB) { throw "dump suspiciously small ($size bytes)" }

    # Verify the archive is readable (table of contents) and mentions our core tables.
    $listCmd = 'pg_restore --list /out/' + $name
    $toc = docker run --rm -v "${OutDir}:/out" $Image sh -c $listCmd
    if ($LASTEXITCODE -ne 0) { throw 'pg_restore --list failed: dump unreadable' }
    foreach ($t in 'detections', 'profiles', 'embeddings', 'alerts') {
        if (-not ($toc | Select-String -SimpleMatch "TABLE DATA public $t ")) { throw "dump is missing table data for $t" }
    }

    Write-Log ("OK {0} {1:N1} MB" -f $name, ($size / 1MB))

    Get-ChildItem $OutDir -Filter 'facial-*.dump' | Sort-Object LastWriteTime -Descending | Select-Object -Skip $Keep | ForEach-Object {
        Remove-Item $_.FullName -Force
        Write-Log ("pruned {0}" -f $_.Name)
    }
}
catch {
    Write-Log ("FAILED {0}" -f $_.Exception.Message)
    exit 1
}
finally {
    Remove-Item Env:\PGURL -ErrorAction SilentlyContinue
}
