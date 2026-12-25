. "$PSScriptRoot/_entorno.ps1"
$env:CAUCE_DATA_DIR = Join-Path ([IO.Path]::GetTempPath()) "cauce-check"
uv run --no-sync ruff check apps scripts tests
uv run --no-sync ruff format --check apps scripts tests
uv run --no-sync python apps/server/manage.py makemigrations --check --dry-run
uv run --no-sync python spec/verificar.py
uv run --no-sync python scripts/cobertura.py
npm --prefix apps/web run build --silent
Write-Host "Todo en orden."
