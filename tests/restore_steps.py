"""Helper process for the restore test. Each call is a fresh start of the program on some data folder."""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "server"))
os.environ["DJANGO_SETTINGS_MODULE"] = "cauce.settings"

import django  # noqa: E402

django.setup()

from core.errors import DomainError  # noqa: E402
from django.conf import settings  # noqa: E402
from django.core.management import call_command  # noqa: E402


def state():
    from core.models import User
    from modules.files.models import StoredFile
    from modules.files.storage import read
    from modules.finance.models import Bill

    first = StoredFile.objects.order_by("pk").first()
    return {
        "debt": str(sum(b.balance for b in Bill.objects.all())),
        "files": StoredFile.objects.count(),
        "first_file_ok": bool(first and len(read(first)) == first.size),
        "users": User.objects.count(),
    }


def main(action, *args):
    from modules.work import backup

    call_command("migrate", verbosity=0)
    if action == "create":
        from core.models import User
        from modules.work.practice import open_practice

        owner = User.objects.create_user("ana", password="camino-largo-al-rio", is_superuser=True)
        open_practice(owner)
        made = backup.create(args[0])
        return {**made, **state()}
    if action == "newer":
        settings.VERSION = "9.9.9"
        real = backup.migrations
        backup.migrations = lambda: [*real(), "core.9999_future"]
        known = backup._known_migrations
        backup._known_migrations = lambda: known() - {"core.9999_future"}
        backup.verify = lambda *a: {"facts": {}}
        made = backup.create(args[0])
        settings.VERSION = "0.1.0"
        args = (made["path"], args[0])
    try:
        out = backup.restore(Path(args[0]), args[1])
    except DomainError as exc:
        return {"error": exc.code, "message": exc.message, **state()}
    return {**out, **state(), "paused": backup.outputs_paused()}


print(json.dumps(main(*sys.argv[1:]), default=str))
