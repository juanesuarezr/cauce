import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from modules.work import backup

from core.errors import DomainError


class Command(BaseCommand):
    help = "Copias cifradas para quien administra el servidor. La clave se lee de CAUCE_BACKUP_PASSWORD."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["create", "verify", "restore"])
        parser.add_argument("path", nargs="?", default="", help="Carpeta de destino, o archivo .cauce")

    def handle(self, action, path, **options):
        password = os.environ.get("CAUCE_BACKUP_PASSWORD", "")
        try:
            if action == "create":
                out = backup.create(password, path)
            else:
                out = getattr(backup, action)(Path(path), password)
        except DomainError as exc:
            raise CommandError(f"{exc.message} {exc.next_action}") from exc
        self.stdout.write(json.dumps(out, default=str, ensure_ascii=False))
