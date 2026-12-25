. "$PSScriptRoot/_entorno.ps1"
Interfaz
Remove-Item build/plantilla.sqlite3 -ErrorAction SilentlyContinue; Plantilla
uv run --no-sync python scripts/avisos.py
uv run --no-sync python -m PyInstaller --noconfirm --distpath dist --workpath build/pyinstaller packaging/cauce.spec
uv run --no-sync python scripts/empacar.py
