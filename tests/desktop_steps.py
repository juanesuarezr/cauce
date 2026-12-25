"""Helper process: opens a data folder with a «next version» that brings one more migration."""

import os
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "apps" / "desktop"), str(root / "apps" / "server")]
import cauce_desktop  # noqa: E402

action = sys.argv[1]
if action in ("upgrade", "broken", "full-disk"):
    # The next version of the program: same migrations plus one.
    here = Path(sys.argv[2])
    here.mkdir(exist_ok=True)
    shutil.copytree(root / "apps/server/modules/work/migrations", here / "proximas", dirs_exist_ok=True)
    last = sorted(p.stem for p in (here / "proximas").glob("0*.py"))[-1]
    sql = "CREATE TABLE prueba_nueva (id integer)"
    if action == "broken":
        sql = [sql, "DELETE FROM finance_bill", "ESTO NO ES SQL"]
    (here / "proximas" / "0999_next.py").write_text(
        "from django.db import migrations\n\n"
        "class Migration(migrations.Migration):\n    atomic = False\n"
        f"    dependencies = [('work', {last!r})]\n    operations = [migrations.RunSQL({sql!r})]\n"
    )
    sys.path.insert(0, str(here))
    from django.conf import settings

    settings.MIGRATION_MODULES = {"work": "proximas"}
    if action == "full-disk":
        cauce_desktop.shutil.disk_usage = lambda _: shutil._ntuple_diskusage(1, 1, 0)

try:
    cauce_desktop.prepare()
except cauce_desktop.Problem as exc:
    print("PROBLEMA:", exc)
if action == "seed":
    from core.models import User
    from modules.work.practice import open_practice

    open_practice(User.objects.create(username="ana", display_name="Ana", is_superuser=True))

from django.db import connection  # noqa: E402

tables = connection.introspection.table_names()
with connection.cursor() as c:
    c.execute("select count(*) from finance_bill")
    print(
        "gastos",
        c.fetchone()[0],
        "nueva",
        "prueba_nueva" in tables,
        "copias",
        len(os.listdir(cauce_desktop.DATA / "backups")),
    )
