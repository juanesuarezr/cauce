"""Self-check with technical facts only: no names, amounts or file contents."""

import platform
import shutil

from core.models import Job
from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


def collect() -> dict:
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "ok": ok, "detail": detail})

    executor = MigrationExecutor(connection)
    pending = len(executor.migration_plan(executor.loader.graph.leaf_nodes()))
    add("Base de datos al día", pending == 0, f"{pending} cambios por aplicar")
    if connection.vendor == "sqlite":
        with connection.cursor() as c:
            c.execute("PRAGMA quick_check")
            result = c.fetchone()[0]
        add("Base de datos íntegra", result == "ok", result[:100])
    free = shutil.disk_usage(settings.DATA_DIR).free
    add("Espacio en disco", free > 500_000_000, f"{free // 1_000_000} MB libres")
    from modules.files.models import StoredFile

    missing = sum(not (settings.FILES_DIR / f).exists() for f in StoredFile.objects.values_list("path", flat=True))
    add("Archivos originales", missing == 0, f"{missing} archivos que no se encuentran")
    add(
        "Trabajo en segundo plano",
        not Job.objects.filter(state="failed").exists(),
        f"{Job.objects.filter(state='failed').count()} trabajos con error",
    )
    add("Interfaz instalada", (settings.WEB_DIST / "index.html").exists(), str(settings.VERSION))
    ocr = shutil.which("tesseract")
    return {
        "version": settings.VERSION,
        "system": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python": platform.python_version(),
        "database": connection.vendor,
        "data_folder": str(settings.DATA_DIR),
        "ocr": bool(ocr),
        "checks": checks,
        "ok": all(c["ok"] for c in checks),
    }
