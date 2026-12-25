. "$PSScriptRoot/_entorno.ps1"
Interfaz; Plantilla
$env:CAUCE_DATA_DIR = "$PWD/.datos-demo"
uv run --no-sync python apps/desktop/cauce_desktop.py @args
