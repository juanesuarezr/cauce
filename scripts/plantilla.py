"""Builds the empty, already migrated database that the package ships."""

import os
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
target = Path(sys.argv[1] if len(sys.argv) > 1 else root / "build" / "plantilla.sqlite3").resolve()
target.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    os.environ |= {"CAUCE_DATA_DIR": tmp, "DJANGO_SETTINGS_MODULE": "cauce.settings"}
    os.environ.pop("DATABASE_URL", None)
    sys.path.insert(0, str(root / "apps" / "server"))
    import django

    django.setup()
    from django.core.management import call_command
    from django.db import connection, connections

    call_command("migrate", verbosity=0)
    target.unlink(missing_ok=True)
    connection.cursor().execute("VACUUM INTO %s", [str(target)])
    connections.close_all()
print(target)
