# PyInstaller, folder mode. Run through scripts/package; the result lands in dist/.
import os
import sys
import tempfile
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# Finding the modules loads the settings, which must not create this person's data folder.
os.environ["CAUCE_DATA_DIR"] = tempfile.mkdtemp(prefix="cauce-paquete-")
root = Path(SPECPATH).parent
server = root / "apps" / "server"
sys.path.insert(0, str(server))
ours = [name for package in ("cauce", "core", "modules", "integrations") for name in collect_submodules(package)]

a = Analysis(
    [str(root / "apps/desktop/cauce_desktop.py")],
    pathex=[str(server)],
    datas=[
        (str(root / "apps/web/dist"), "apps/web/dist"),
        (str(root / "build/plantilla.sqlite3"), "build"),
        (str(root / "spec/tareas.json"), "spec"),
        (str(root / "spec/catalogo.txt"), "spec"),
        (str(root / "rules"), "rules"),
        (str(root / "LICENSE"), "."),
        (str(root / "NOTICE"), "."),
        (str(root / "THIRD_PARTY_NOTICES.md"), "."),
        *collect_data_files("rest_framework"),
        *collect_data_files("drf_spectacular"),
        *collect_data_files("reportlab"),
    ],
    hiddenimports=[*ours, *collect_submodules("rest_framework"), *collect_submodules("drf_spectacular"), *collect_submodules("django.contrib.auth"),
                   *collect_submodules("django.contrib.contenttypes"), *collect_submodules("django.contrib.sessions"), *collect_submodules("django.db.backends.sqlite3"), "whitenoise.middleware"],
    excludes=["pytest", "hypothesis", "psycopg", "IPython", "matplotlib", "numpy", "PyInstaller"],
)
pyz = PYZ(a.pure)
icon = {"darwin": "icono.icns", "win32": "icono.ico"}.get(sys.platform)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="cauce", console=False, icon=str(root / "packaging" / icon) if icon else None)
out = COLLECT(exe, a.binaries, a.datas, name="cauce")
if sys.platform == "darwin":
    app = BUNDLE(out, name="Cauce.app", icon=str(root / "packaging/icono.icns"), bundle_identifier="co.cauce.escritorio", version="0.1.0",
                 info_plist={"NSHighResolutionCapable": True, "CFBundleDisplayName": "Cauce", "LSMinimumSystemVersion": "12.0"})
