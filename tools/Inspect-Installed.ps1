param(
    [Parameter(Mandatory = $true)][string]$Project,
    [switch]$Private
)
$ErrorActionPreference = 'Stop'
Push-Location (Resolve-Path -LiteralPath $Project).Path
try {
    if ($Private) {
        docker compose exec -T snaparchive python -m snaparchive doctor
        if ($LASTEXITCODE -ne 0) { throw 'Doctor failed.' }
    }
    else {
        docker compose exec -T snaparchive python -m snaparchive support-report
        if ($LASTEXITCODE -ne 0) { throw 'Support report unavailable; older versions may require local-only -Private.' }
    }
    @'
import hashlib, json
from pathlib import Path
import snaparchive
root = Path(snaparchive.__file__).parent
names = ['__init__.py','__main__.py','app.py','app_router.py','archive.py','control.py','diagnostics.py','extract.py','health.py','http.py','maintenance.py','metadata.py','privacy.py','quality.py','scheduler.py','streams.py']
print(json.dumps({'visible_source_version': snaparchive.__version__, 'source_sha256': {
    name: hashlib.sha256((root/name).read_bytes()).hexdigest() if (root/name).is_file() else None
    for name in names
}, 'database_opened': False, 'files_modified': False}, indent=2))
'@ | docker compose exec -T snaparchive python -
    if ($LASTEXITCODE -ne 0) { throw 'Source fingerprint inspection failed.' }
    if ($Private) {
        docker compose exec -T snaparchive python -m snaparchive health
        if ($LASTEXITCODE -ne 0) {
            Write-Host 'Health is not ready/healthy yet; inspect the printed stage and progress before restarting.'
        }
    }
}
finally { Pop-Location }
