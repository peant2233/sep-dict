# Launch the local SEP dictionary. Usage: .\start.ps1 [-Port 8787]
param(
    [int]$Port = 8787
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path -LiteralPath 'data\sep.db')) {
    Write-Host 'data\sep.db not found. Build the local database first:'
    Write-Host '  python -m pip install -r requirements-build.txt'
    Write-Host '  python scripts\fetch_sources.py'
    Write-Host '  python -m sepdict.build'
    exit 1
}

if ($Port -eq 8787) {
    try {
        Invoke-WebRequest -Uri 'http://127.0.0.1:8787/api/meta' -UseBasicParsing -TimeoutSec 2 | Out-Null
        Start-Process 'http://127.0.0.1:8787/'
        exit 0
    } catch { }
}

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $cmd = Get-Command py -ErrorAction SilentlyContinue
    if ($cmd) {
        & $cmd.Source -3 server.py --open --port $Port
        exit $LASTEXITCODE
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) {
        & $cmd.Source server.py --open --port $Port
        exit $LASTEXITCODE
    }
    Write-Host 'Python was not found. Install Python 3.10+ and run: python server.py --open'
    exit 1
}
& $python server.py --open --port $Port
