import getpass
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.errors import DomainError
from core.identity import _check_password, _recovery
from core.models import User


class Command(BaseCommand):
    help = "Crea la cuenta principal de un servidor de equipo. La contraseña se pide aquí o se lee de CAUCE_ADMIN_PASSWORD."

    def add_arguments(self, parser):
        parser.add_argument("usuario")
        parser.add_argument("nombre")

    def handle(self, usuario, nombre, **options):
        if User.objects.filter(is_superuser=True).exists():
            raise CommandError("Este servidor ya tiene una cuenta principal.")
        user = User(username=usuario.lower(), display_name=nombre, is_superuser=True)
        password = os.environ.get("CAUCE_ADMIN_PASSWORD") or getpass.getpass("Contraseña (mínimo 12 caracteres): ")
        try:
            _check_password(password, user)
        except DomainError as exc:
            raise CommandError(exc.fields["password"]) from exc
        user.set_password(password)
        with transaction.atomic():
            user.save()
            code = _recovery(user)
        self.stdout.write(f"Cuenta creada. Código de recuperación, guárdalo fuera de este equipo: {code}")
