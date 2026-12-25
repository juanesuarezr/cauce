. "$PSScriptRoot/_entorno.ps1"
Interfaz; Plantilla
uv run --no-sync python -m pytest -q @args
npm --prefix apps/web test --silent
npm --prefix apps/web run e2e --silent
