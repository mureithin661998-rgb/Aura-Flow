# start.ps1 – Start the Shopkeeper Bot Flask server
# Usage (from project root): .\start.ps1
# Or with a custom port:      .\start.ps1 -Port 8000

param(
    [int]$Port = 5000
)

$VenvPython = Join-Path $PSScriptRoot ".." ".venv" "Scripts" "python.exe"
$VenvPython = [System.IO.Path]::GetFullPath($VenvPython)
$BackendDir  = Join-Path $PSScriptRoot "backend"

if (-not (Test-Path $VenvPython)) {
    Write-Error "Python venv not found at $VenvPython. Run: python -m venv .venv (from the Documents folder)"
    exit 1
}

$env:PYTHONPATH = $BackendDir
$env:PORT       = $Port

Write-Host "Starting Shopkeeper Bot on http://localhost:$Port ..." -ForegroundColor Green
Set-Location $BackendDir
& $VenvPython app.py
