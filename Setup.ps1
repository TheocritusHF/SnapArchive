$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (!(Test-Path '.venv\Scripts\python.exe')) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 is required.' }
}
& '.\.venv\Scripts\python.exe' -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'
if ($LASTEXITCODE -ne 0) { throw 'This project requires Python 3.12. Recreate its .venv using a newer Python.' }
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
if (!(Test-Path 'config.json')) { Copy-Item 'config.example.json' 'config.json' }
& '.\.venv\Scripts\python.exe' -m snaparchive doctor
if ($LASTEXITCODE -ne 0) { throw 'Configuration check failed.' }
Write-Host 'Setup complete. Add a public username to config.json, then run a probe.'
