"""Public trial: each visitor gets a practice company of their own, and it disappears after a few days."""

import secrets
import time
from datetime import date, timedelta

from core.errors import DomainError, NotFound
from core.identity import session_state
from core.jobs import drain
from core.models import Membership, Organization, User
from django.conf import settings
from django.contrib.auth import login
from django.contrib.sessions.models import Session
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import practice

LIFE = timedelta(days=3)
# shortcut: limits for the whole trial, not per visitor; add a firewall rule per address if someone abuses it.
PER_HOUR, ALIVE = 60, 200
# Building a company takes over ten seconds against a remote database, so a few wait ready.
SPARES = 3


def visitors():
    return User.objects.filter(username__startswith="demo-", is_superuser=False)


def spares():
    """Visitors who have not arrived yet: signing in is what fills last_login."""
    return visitors().filter(last_login=None, date_joined__gt=timezone.now() - LIFE)


def catch_up(org):
    from .api import tick_company

    tick_company(org, date.today())
    drain(limit=40, org=org, ahead=timedelta(seconds=10))


def prepare() -> User:
    user = User(username=f"demo-{secrets.token_hex(8)}", display_name="Visitante")
    user.set_unusable_password()
    user.save()
    catch_up(practice.open_practice(user))
    return user


def forget(visitor: User):
    """The visitor, their company, its files and everyone who only existed inside it."""
    orgs = list(Organization.objects.filter(mode="practice", memberships__user=visitor))
    people = {visitor.pk, *Membership.objects.filter(org__in=orgs).values_list("user_id", flat=True)}
    with transaction.atomic():
        for org in orgs:
            practice.wipe(org)
        User.objects.filter(pk__in=people, is_superuser=False, memberships=None).delete()


class DemoView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if not settings.DEMO:
            raise NotFound()
        if request.user.is_authenticated:
            return Response(session_state(request))
        now = timezone.now()
        # Two per visit: the trial cleans up faster than it grows, without a scheduled job.
        for old in visitors().filter(date_joined__lt=now - LIFE).order_by("date_joined")[:2]:
            forget(old)
        Session.objects.filter(expire_date__lt=now).delete()
        arrived = visitors().filter(last_login__gt=now - timedelta(hours=1)).count()
        if arrived >= PER_HOUR or visitors().count() >= ALIVE:
            raise DomainError(
                "demo_full",
                "Hay muchas personas probando Cauce ahora.",
                status=429,
                next_action="Vuelve a intentar en una hora.",
                retryable=True,
            )
        with transaction.atomic():
            locked = {"skip_locked": True} if connection.features.has_select_for_update_skip_locked else {}
            user = spares().select_for_update(**locked).order_by("date_joined").first() or prepare()
            user.date_joined = now
            user.save()
            org = practice.open_practice(user)
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session["persona"] = org.policies["default_persona"]
        return Response(session_state(request), status=201)


class SparesView(APIView):
    """Refills the ready companies. Each arrival asks for it, and so does a daily visit from the host."""

    permission_classes = [AllowAny]

    def get(self, request):
        if not settings.DEMO:
            raise NotFound()
        until = time.monotonic() + 30
        while time.monotonic() < until:
            with transaction.atomic():
                if connection.vendor == "postgresql":
                    with connection.cursor() as c:
                        c.execute("SELECT pg_try_advisory_xact_lock(215)")
                        if not c.fetchone()[0]:
                            break  # someone else is already doing it
                if spares().count() >= SPARES or visitors().count() >= ALIVE:
                    break
                prepare()
        return Response({"ready": spares().count()})
