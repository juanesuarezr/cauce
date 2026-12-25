# Shared by the scripts. Installs what is missing the first time.
set -eu
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "Falta uv. Instálalo desde https://docs.astral.sh/uv/"; exit 1; }
command -v npm >/dev/null || { echo "Falta Node 22.12 o posterior. Instálalo desde https://nodejs.org/"; exit 1; }
uv sync --quiet --all-extras
[ -d apps/web/node_modules ] || npm --prefix apps/web ci --no-fund --no-audit
PY="uv run --no-sync python"
interfaz() { npm --prefix apps/web run build --silent; }
plantilla() { [ -f build/plantilla.sqlite3 ] || $PY scripts/plantilla.py; }
