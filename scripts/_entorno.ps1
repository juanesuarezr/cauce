$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Join-Path $PSScriptRoot "..")
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "Falta uv. Instálalo desde https://docs.astral.sh/uv/" }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "Falta Node 22.12 o posterior. Instálalo desde https://nodejs.org/" }
uv sync --quiet --all-extras
if (-not (Test-Path apps/web/node_modules)) { npm --prefix apps/web ci --no-fund --no-audit }
function Interfaz { npm --prefix apps/web run build --silent }
function Plantilla { if (-not (Test-Path build/plantilla.sqlite3)) { uv run --no-sync python scripts/plantilla.py } }
