param(
    [Parameter(Mandatory = $true)][string]$Project,
    [Parameter(Mandatory = $true)][string]$BackupRoot,
    [ValidateRange(1, 1000)][int]$Sample = 5
)

$ErrorActionPreference = 'Stop'
$Project = (Resolve-Path -LiteralPath $Project).Path
if (-not (Test-Path -LiteralPath (Join-Path $Project 'config.json') -PathType Leaf)) {
    throw 'Choose the installed SnapArchive project containing config.json.'
}
if (-not (Test-Path -LiteralPath $BackupRoot -PathType Container)) {
    throw 'Backup drive/folder is unavailable.'
}
$stamp = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + ([guid]::NewGuid().ToString('N').Substring(0, 8))
$containerSnapshot = "/app/data/backups/verify-$stamp"
$localSnapshot = Join-Path $Project "data\backups\verify-$stamp"
$destination = Join-Path $BackupRoot "Verification\SnapArchive-$stamp"
if (Test-Path -LiteralPath $destination) { throw 'Verification destination already exists.' }

Push-Location $Project
try {
    docker compose exec -T snaparchive python -m snaparchive backup --output $containerSnapshot
    if ($LASTEXITCODE -ne 0) { throw 'Online state snapshot failed.' }
    docker compose exec -T snaparchive python -m snaparchive verify-backup $containerSnapshot --media-root /app/data --sample $Sample
    if ($LASTEXITCODE -ne 0) { throw 'Local snapshot verification failed.' }
    if (-not (Test-Path -LiteralPath (Join-Path $localSnapshot 'manifest.json') -PathType Leaf)) {
        throw 'Snapshot is not at the expected bind-mounted data path; inspect the Compose mount.'
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
    Copy-Item -LiteralPath $localSnapshot -Destination $destination -Recurse -ErrorAction Stop
    foreach ($file in Get-ChildItem -LiteralPath $localSnapshot -Recurse -File -Force) {
        $relative = $file.FullName.Substring($localSnapshot.Length).TrimStart([char]'\')
        $copy = Join-Path $destination $relative
        if (-not (Test-Path -LiteralPath $copy -PathType Leaf)) { throw "Missing copied file: $relative" }
        if ((Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne
            (Get-FileHash -LiteralPath $copy -Algorithm SHA256).Hash) {
            throw "Copy hash differs: $relative"
        }
    }
    # Only this verification command runs. No second watch/once writer starts.
    docker compose run --rm --no-deps --volume "${destination}:/restore:ro" snaparchive python -m snaparchive verify-backup /restore --media-root /app/data --sample $Sample
    if ($LASTEXITCODE -ne 0) { throw 'The copied backup failed verification.' }
    Write-Host "PASS: Copied state backup verified against sampled existing media: $destination"
    Write-Host 'Media and JSON files are NOT copied by this state-only check. Keep full/cloud backup coverage.'
}
finally {
    Pop-Location
}
