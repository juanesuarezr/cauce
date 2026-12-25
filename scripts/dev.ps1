. "$PSScriptRoot/_entorno.ps1"
Plantilla
if (-not (Test-Path apps/web/dist)) { Interfaz }
$env:CAUCE_DATA_DIR = "$PWD/.datos"; $env:CAUCE_TRUSTED_ORIGINS = "http://127.0.0.1:5173"
$api = Start-Process uv -ArgumentList "run --no-sync python apps/desktop/cauce_desktop.py --sin-ventana --puerto 8765" -NoNewWindow -PassThru
Write-Host "Usa la dirección que aparece abajo, con el puerto 5173 en lugar de 8765."
try { npm --prefix apps/web run dev -- --host 127.0.0.1 } finally { Stop-Process $api }
