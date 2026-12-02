<#
.SYNOPSIS
One-step Windows installer & verifier for Channel Desk.
Usage: .\install.ps1 [-NoLaunch] [-SkipTests]
#>
param(
    [switch]$NoLaunch,
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Require-Command($Name, $InstallHint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        Write-Error "Missing prerequisite '$Name'. $InstallHint"
    }
}

Write-Host "==> Checking prerequisites (Python, Node.js, npm, FFmpeg, FFprobe)..." -ForegroundColor Cyan
Require-Command "python" "Install Python 3.12+ from https://www.python.org/downloads/ and add it to PATH."
Require-Command "node" "Install Node.js 22+ LTS from https://nodejs.org/ and add it to PATH."
Require-Command "npm" "Ensure npm is installed alongside Node.js."
Require-Command "ffmpeg" "Install FFmpeg/FFprobe (e.g. 'winget install Gyan.FFmpeg') and restart your terminal."
Require-Command "ffprobe" "Ensure ffprobe is on PATH alongside ffmpeg."

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "==> Creating Python virtual environment (.venv)..." -ForegroundColor Cyan
    python -m venv .venv
}

Write-Host "==> Installing locked Python dependencies..." -ForegroundColor Cyan
& .venv\Scripts\python.exe -m pip install --upgrade pip -q
& .venv\Scripts\python.exe -m pip install -r requirements.lock -q

Write-Host "==> Installing Node dependencies..." -ForegroundColor Cyan
npm ci --silent

Write-Host "==> Building production frontend (TypeScript + Vite)..." -ForegroundColor Cyan
npm run build

if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
    Copy-Item ".env.example" ".env"
    Write-Host "==> Created .env from .env.example (edit .env if you want to bind custom skill directories or keys)." -ForegroundColor Yellow
}

Write-Host "==> Initializing local SQLite database & Alembic migrations..." -ForegroundColor Cyan
& .venv\Scripts\python.exe -c "import db; db.init(); print('Database initialized at:', db.PRIVATE / 'desk.db')"

if (-not $SkipTests) {
    Write-Host "==> Running backend & frontend verification tests..." -ForegroundColor Cyan
    & .venv\Scripts\python.exe -m pytest -q
    npm test
}

Write-Host ""
Write-Host "Channel Desk installed cleanly!" -ForegroundColor Green
Write-Host "Open http://127.0.0.1:8765 once started. Run .\stop.bat anytime to stop cleanly." -ForegroundColor Gray

if (-not $NoLaunch) {
    Write-Host "==> Starting Channel Desk server..." -ForegroundColor Cyan
    & .venv\Scripts\python.exe launch.py
}
