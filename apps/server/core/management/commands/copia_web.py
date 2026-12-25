import json
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from django.core.management.base import BaseCommand, CommandError
from modules.work import hosted_copy

from core.errors import DomainError


class Command(BaseCommand):
    help = "Copias del servicio en internet: crear la llave, comprobar una copia o restaurarla en una base nueva."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["llave", "comprobar", "restaurar"])
        parser.add_argument("llave", type=Path, help="Archivo de la llave privada")
        parser.add_argument("copia", type=Path, nargs="?", help="Archivo .cauceweb")

    def handle(self, action, llave, copia, **options):
        if action == "llave":
            key = X25519PrivateKey.generate()
            # Never over an existing one: it would leave earlier copies closed forever.
            with os.fdopen(os.open(llave, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write(key.private_bytes_raw().hex() + "\n")
            self.stdout.write(key.public_key().public_bytes_raw().hex())
            return
        if not copia:
            raise CommandError("Falta el archivo de la copia.")
        private = llave.read_text().strip()
        try:
            if action == "restaurar":
                out = hosted_copy.restore(copia, private)
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    out = hosted_copy.check(copia, private, Path(tmp))
        except DomainError as exc:
            raise CommandError(exc.message) from exc
        self.stdout.write(json.dumps({k: out[k] for k in ("version", "created", "facts")}, ensure_ascii=False))
