"""Local accounts, sessions, companies and the people in them."""

import json
import secrets
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import QuerySet
from django.middleware.csrf import get_token
from django.urls import path
from django.utils import timezone
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .actions import actions_for
from .api import _URLS as URLS
from .api import BASE, REAUTH_SECONDS, RESOURCES, Money, OrgView, command, query, recent_login
from .context import current
from .errors import Conflict, DomainError, NotFound
from .models import (
    AuditEvent,
    Connection,
    Delegation,
    Draft,
    Grant,
    LoginFailure,
    Membership,
    Organization,
    SearchEntry,
    User,
    audit,
    normalize,
)
from .permissions import ALL_CAPS, ROLE_CAPS, ROLES, can, capabilities, require

MAX_FAILURES, LOCK = 5, timedelta(minutes=10)
LINES = {
    "hydraulic": "Hidráulica",
    "environmental": "Consultoría ambiental",
    "supervision": "Interventoría y supervisión",
    "lab": "Laboratorio de aguas",
    "other": "Otros servicios técnicos",
}


class LaunchSecret:
    """One-time secret delivered by the launcher. It never reaches the server log or the browser history."""

    value: str | None = None

    @classmethod
    def new(cls) -> str:
        cls.value = secrets.token_urlsafe(32)
        return cls.value

    @classmethod
    def redeem(cls, sent: str) -> bool:
        ok = bool(cls.value) and secrets.compare_digest(cls.value, sent)
        if ok:
            cls.value = None
        return ok


def body(request, **fields):
    data = type("Body", (serializers.Serializer,), fields)(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


def _companies(user):
    rows = Membership.objects.filter(user=user, active=True).select_related("org").order_by("org__mode", "org__name")
    return [{"id": str(m.org.pk), "name": m.org.name, "mode": m.org.mode, "lines": m.org.lines} for m in rows]


def session_state(request):
    user = request.user
    out = {
        "version": settings.VERSION,
        "server": settings.SERVER_MODE,
        "assistants": settings.MCP,
        "demo": settings.DEMO,
        "setup_needed": not User.objects.filter(is_superuser=True).exists(),
        "launched": bool(request.session.get("launch")),
        "authenticated": user.is_authenticated,
        "csrf": get_token(request),
        "idle_minutes": user.idle_minutes if user.is_authenticated else settings.IDLE_MINUTES,
        "visitor": user.is_authenticated and user.visitor,
    }
    if user.is_authenticated:
        out |= {
            "user": {"id": user.pk, "name": str(user), "username": user.username, "detail_level": user.detail_level},
            "companies": _companies(user),
        }
    return out


class SessionView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(session_state(request))


class ClaimView(APIView):
    """Exchanges the launcher's secret for a session mark that allows creating the first administrator."""

    permission_classes = [AllowAny]

    def post(self, request):
        data = body(request, secret=serializers.CharField(max_length=200))
        if not LaunchSecret.redeem(data["secret"]):
            raise DomainError(
                "bad_secret", "Este enlace ya se usó.", status=403, next_action="Pulsa «Abrir» en la ventana de Cauce."
            )
        request.session["launch"] = True
        return Response(session_state(request))


def _check_password(password, user=None):
    try:
        validate_password(password, user)
    except ValidationError as exc:
        raise DomainError(
            "weak_password", "Elige una contraseña más segura.", fields={"password": " ".join(exc.messages)}
        ) from exc


def _recovery(user) -> str:
    code = "-".join(secrets.token_hex(2).upper() for _ in range(5))
    user.recovery_hash = make_password(code)
    user.save()
    return code


class SetupView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        data = body(
            request,
            display_name=serializers.CharField(max_length=80),
            username=serializers.RegexField(r"^[\w.@+-]{3,60}$"),
            password=serializers.CharField(max_length=200),
        )
        if not request.session.get("launch"):
            raise DomainError("not_launched", "Abre Cauce desde su ventana para crear la primera cuenta.", status=403)
        user = User(username=data["username"].lower(), display_name=data["display_name"], is_superuser=True)
        _check_password(data["password"], user)
        user.set_password(data["password"])
        with transaction.atomic():
            if User.objects.filter(is_superuser=True).exists():
                raise Conflict(
                    "already_setup",
                    "Esta instalación ya tiene una cuenta principal.",
                    next_action="Entra con tu usuario.",
                )
            user.save()
            code = _recovery(user)
            current().user = user
            audit("user.setup")
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session["reauth_at"] = time.time()
        return Response({**session_state(request), "recovery_code": code}, status=201)


def _new_user(data) -> User:
    name = data["username"].lower()
    # The hosted service deletes demo-* after three days, and practica-* are the characters of each example.
    if name.startswith(("demo-", "practica-", "borrada-")) or User.objects.filter(username=name).exists():
        raise Conflict("username_taken", "Ese usuario ya existe.", fields={"username": "Elige otro usuario."})
    user = User(username=name, display_name=data.get("display_name", ""))
    _check_password(data["password"], user)
    user.set_password(data["password"])
    user.save()
    return user


# shortcut: one limit for the whole service, not per person; add a firewall rule per address if someone abuses it.
SIGNUPS_PER_HOUR, COMPANIES_PER_ACCOUNT = 30, 5


class SignupView(APIView):
    """Hosted service only. Elsewhere the owner creates the first account and invites the rest."""

    permission_classes = [AllowAny]

    def post(self, request):
        if not settings.DEMO:
            raise NotFound()
        data = body(
            request,
            display_name=serializers.CharField(max_length=80),
            username=serializers.RegexField(r"^[\w.@+-]{3,60}$"),
            password=serializers.CharField(max_length=200),
        )
        # Visitors and example characters have no usable password, which Django marks with «!».
        recent = User.objects.filter(date_joined__gt=timezone.now() - timedelta(hours=1))
        if recent.exclude(password__startswith="!").count() >= SIGNUPS_PER_HOUR:  # noqa: S106
            raise DomainError(
                "signup_full",
                "Se crearon muchas cuentas en la última hora.",
                status=429,
                next_action="Vuelve a intentar más tarde.",
                retryable=True,
            )
        with transaction.atomic():
            user = _new_user(data)
            code = _recovery(user)
            current().user = user
            audit("user.setup")
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session["reauth_at"] = time.time()
        return Response({**session_state(request), "recovery_code": code}, status=201)


def _guard(username):
    since = timezone.now() - LOCK
    LoginFailure.objects.filter(at__lt=since).delete()
    if LoginFailure.objects.filter(username=username, at__gte=since).count() >= MAX_FAILURES:
        raise DomainError(
            "too_many_attempts", "Hubo varios intentos fallidos. Espera diez minutos.", status=429, retryable=True
        )


class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        data = body(
            request, username=serializers.CharField(max_length=150), password=serializers.CharField(max_length=200)
        )
        name = data["username"].strip().lower()
        _guard(name)
        user = authenticate(request, username=name, password=data["password"])
        if user is None:
            LoginFailure.objects.create(username=name)
            raise DomainError(
                "bad_login",
                "El usuario o la contraseña no coinciden.",
                status=401,
                next_action="Revisa los datos o usa tu código de recuperación.",
            )
        LoginFailure.objects.filter(username=name).delete()
        login(request, user)
        request.session["reauth_at"] = time.time()
        current().user = user
        audit("user.login")
        return Response(session_state(request))


class RecoverView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        data = body(
            request,
            username=serializers.CharField(max_length=150),
            code=serializers.CharField(max_length=60),
            password=serializers.CharField(max_length=200),
        )
        name = data["username"].strip().lower()
        _guard(name)
        user = User.objects.filter(username=name, is_active=True).first()
        if (
            user is None
            or not user.recovery_hash
            or not check_password(data["code"].strip().upper(), user.recovery_hash)
        ):
            LoginFailure.objects.create(username=name)
            raise DomainError("bad_code", "El usuario o el código no coinciden.", status=401)
        _check_password(data["password"], user)
        user.set_password(data["password"])
        code = _recovery(user)
        _end_sessions(user)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        current().user = user
        audit("user.recover")
        return Response({**session_state(request), "recovery_code": code})


class LogoutView(APIView):
    def post(self, request):
        logout(request)
        return Response(session_state(request))


def _prove(request):
    data = body(request, password=serializers.CharField(max_length=200))
    _guard(request.user.username)
    if not request.user.check_password(data["password"]):
        LoginFailure.objects.create(username=request.user.username)
        raise DomainError(
            "bad_login", "La contraseña no coincide.", status=401, fields={"password": "Revisa la contraseña."}
        )


class ReauthView(APIView):
    def post(self, request):
        _prove(request)
        request.session["reauth_at"] = time.time()
        return Response({"seconds": REAUTH_SECONDS})


def _leaving(user):
    """What happens to each company if this account goes: it closes, it stays with others, or it needs a manager first."""
    out = {"close": [], "stay": [], "blocked": []}
    for m in Membership.objects.filter(user=user).select_related("org").order_by("org__name"):
        others = list(m.org.memberships.filter(active=True, user__is_active=True).exclude(user=user))
        if m.org.practice or (m.active and not others):
            out["close"].append(m.org)
        elif not m.active or any(can(x, "member.write") for x in others):
            out["stay"].append(m.org)
        else:
            out["blocked"].append(m.org)
    return out


def _delete_account(user):
    from modules.work.practice import wipe

    # Nobody can join or leave these companies until this ends.
    list(Organization.objects.select_for_update(of=("self",)).filter(memberships__user=user).order_by("pk"))
    plan = _leaving(user)
    if plan["blocked"]:
        raise Conflict(
            "last_manager",
            f"Nadie más administra los accesos de {plan['blocked'][0].name}.",
            next_action="Dale ese permiso a otra persona o retira a las demás.",
        )
    characters = User.objects.filter(username__startswith="practica-", memberships__org__in=plan["close"])
    characters = list(characters.values_list("pk", flat=True))
    for org in plan["close"]:
        wipe(org, closing_account=True)
    User.objects.filter(pk__in=characters, memberships=None).delete()
    for org in plan["stay"]:
        audit("member.leave", org=org, member=str(user))
    Membership.objects.filter(user=user).delete()
    _end_sessions(user)
    LoginFailure.objects.filter(username=user.username).delete()
    # Their own sign-ins belong to no company. What they did inside one stays in its history.
    QuerySet(AuditEvent).filter(org=None, actor_id=user.pk)._raw_delete("default")
    if not plan["stay"]:
        user.delete()
        return
    # Documents of the companies that stay still point here, so only an empty shell is left.
    Draft.objects.filter(user=user).delete()
    user.username, user.display_name = f"borrada-{secrets.token_hex(8)}", "Cuenta borrada"
    user.first_name = user.last_name = user.email = user.recovery_hash = ""
    user.is_active, user.last_login = False, None
    user.set_unusable_password()
    user.save()


class AccountView(APIView):
    def _own(self, request):
        """Only on the hosted service: elsewhere the owner's account is the key to the installation."""
        if not settings.DEMO or request.user.visitor:
            raise NotFound()

    def get(self, request):
        self._own(request)
        return Response({k: [o.name for o in v] for k, v in _leaving(request.user).items()})

    def delete(self, request):
        self._own(request)
        _prove(request)
        with transaction.atomic():
            _delete_account(request.user)
        logout(request)
        return Response(session_state(request))

    def patch(self, request):
        data = body(
            request,
            display_name=serializers.CharField(max_length=80, required=False),
            detail_level=serializers.ChoiceField(["guided", "advanced"], required=False),
            password=serializers.CharField(max_length=200, required=False),
            new_recovery_code=serializers.BooleanField(default=False),
        )
        user, extra = request.user, {}
        if "password" in data or data["new_recovery_code"]:
            recent_login(request)
        if "password" in data:
            _check_password(data["password"], user)
            user.set_password(data["password"])
            _end_sessions(user, keep=request.session.session_key)
        user.display_name = data.get("display_name", user.display_name)
        user.detail_level = data.get("detail_level", user.detail_level)
        user.save()
        if "password" in data:
            update_session_auth_hash(request, user)
        if data["new_recovery_code"]:
            extra["recovery_code"] = _recovery(user)
        return Response({**session_state(request), **extra})


def _sessions(user):
    for s in Session.objects.filter(expire_date__gt=timezone.now()):
        if s.get_decoded().get("_auth_user_id") == str(user.pk):
            yield s


def _end_sessions(user, keep=None):
    n = 0
    for s in _sessions(user):
        if s.session_key != keep:
            s.delete()
            n += 1
    Connection.objects.filter(user=user).delete()
    return n


class SessionsView(APIView):
    """How many places this account is open in, and a way to close the others."""

    def get(self, request):
        rows = list(_sessions(request.user))
        return Response({"open": len(rows), "others": sum(s.session_key != request.session.session_key for s in rows)})

    def delete(self, request):
        return Response({"closed": _end_sessions(request.user, request.session.session_key)})


OWNER_ROLES = [
    "gerencia",
    "administracion",
    "contabilidad",
    "tesoreria",
    "direccion_proyecto",
    "laboratorio",
    "calidad",
    "talento_humano",
    "tecnico",
]


def create_company(user, data):
    from modules.compliance.engine import load_library
    from modules.ledger.services import install_chart
    from modules.work.automation import install

    org = Organization.objects.create(**data)
    m = Membership.objects.create(org=org, user=user, roles=OWNER_ROLES)
    ctx = current()
    ctx.org, ctx.user, ctx.membership = org, user, m
    install_chart(org)
    load_library(org)
    install(org)
    audit("company.create", None, mode=org.mode)
    return org


class CompaniesView(APIView):
    def get(self, request):
        return Response({"results": _companies(request.user)})

    def post(self, request):
        data = body(
            request,
            mode=serializers.ChoiceField(["real", "practice"]),
            name=serializers.CharField(max_length=160, required=False),
            legal_name=serializers.CharField(max_length=200, required=False, allow_blank=True),
            nit=serializers.CharField(max_length=20, required=False, allow_blank=True),
            municipality=serializers.CharField(max_length=80, required=False, allow_blank=True),
            lines=serializers.ListField(child=serializers.ChoiceField(list(LINES)), required=False),
        )
        with transaction.atomic():
            if data["mode"] == "practice":
                from modules.work.practice import open_practice

                org = open_practice(request.user)
            else:
                if not data.get("name"):
                    raise DomainError(
                        "name_required", "Escribe el nombre de tu empresa.", fields={"name": "Completa el nombre."}
                    )
                if settings.DEMO:
                    if request.user.visitor:
                        raise DomainError("forbidden", "Crea una cuenta para abrir tu empresa.", status=403)
                    own = Membership.objects.filter(user=request.user, org__mode="real").count()
                    if own >= COMPANIES_PER_ACCOUNT:
                        raise DomainError("too_many_companies", "Tu cuenta llegó al máximo de empresas.", status=403)
                elif not request.user.is_superuser:
                    raise DomainError("forbidden", "Solo la cuenta principal puede crear empresas.", status=403)
                org = create_company(request.user, data)
        request.session.pop("persona", None)
        if org.practice:
            request.session["persona"] = org.policies.get("default_persona")
        return Response({"id": str(org.pk), "name": org.name, "mode": org.mode}, status=201)


# --- Inside a company ----------------------------------------------------------------------------------------------
def describe_field(f, editable):
    kind = {
        "MoneyField": "money",
        "ScaledDecimalField": "decimal",
        "DateField": "date",
        "DateTimeField": "datetime",
        "BooleanField": "boolean",
        "TextField": "longtext",
        "JSONField": "json",
        "PositiveSmallIntegerField": "integer",
        "PositiveIntegerField": "integer",
        "EmailField": "email",
        "URLField": "url",
    }.get(type(f).__name__, "text")
    out = {
        "key": f.name,
        "label": str(f.verbose_name)[:1].upper() + str(f.verbose_name)[1:],
        "type": kind,
        "editable": f.name in editable,
        "help": str(f.help_text),
    }
    out["required"] = not (f.blank or f.null or f.has_default() or f.many_to_many or kind == "boolean")
    if f.choices:
        out |= {"type": "choice", "choices": [{"value": k, "label": v} for k, v in f.choices]}
    if f.is_relation:
        model = f.related_model
        res = next((r.name for r in RESOURCES.values() if r.model is model), "members" if model is User else "")
        out |= {"type": "refs" if f.many_to_many else "ref", "resource": res}
    if f.has_default() and not callable(f.default) and isinstance(f.default, str | int | bool):
        out["default"] = f.default
    return out


@query("meta", cap="task.read", summary="Recursos, campos y permisos de esta persona")
def meta(ctx, request):
    m, org = ctx.membership, ctx.org
    caps = capabilities(m)
    resources = {}
    actions = actions_for(caps)
    for r in RESOURCES.values():
        if r.read not in caps:
            continue
        fields = {f.name: f for f in r.model._meta.get_fields() if getattr(f, "concrete", False)}
        editable = set(r.editable_fields.split())
        names = [n for n in dict.fromkeys([*r.fields.split(), *r.editable_fields.split()]) if n in fields]
        resources[r.name] = {
            "label": r.label,
            "singular": r.singular,
            "help": r.help,
            "section": r.section,
            "list_fields": r.list_fields.split(),
            "filters": r.filters.split(),
            "search": bool(getattr(r.model, "search_fields", ())),
            "actions": actions.get(r.name, []),
            "can_edit": bool(r.write and r.write in caps and editable),
            "extra": list(r.extra),
            "can_create": bool(r.write and r.creatable and r.write in caps),
            "fields": [describe_field(fields[n], editable) for n in names],
        }
    people = org.memberships.filter(active=True).select_related("user").order_by("created_at")
    return {
        "org": org_data(org),
        "me": {
            "membership": m.pk,
            "name": str(m.user),
            "roles": m.roles,
            "role_labels": [ROLES.get(r, r) for r in m.roles],
            "caps": sorted(caps),
        },
        "resources": resources,
        "roles": ROLES,
        "lines": LINES,
        "people": [
            {"id": p.user_id, "membership": p.pk, "label": str(p.user), "roles": [ROLES.get(r, r) for r in p.roles]}
            for p in people
        ],
        "personas": [{"id": p.pk, "name": str(p.user), "roles": [ROLES.get(r, r) for r in p.roles]} for p in people]
        if org.practice
        else [],
    }


def org_data(org):
    return {
        "id": org.pk,
        "name": org.name,
        "legal_name": org.legal_name,
        "nit": org.nit,
        "municipality": org.municipality,
        "mode": org.mode,
        "lines": org.lines,
        "fiscal_profile": org.fiscal_profile,
        "policies": {k: v for k, v in org.policies.items() if k != "default_persona"},
        "version": org.version,
        "currency": org.currency,
    }


POLICIES = {"second_approval_over", "daily_payment_limit", "double_check_new_beneficiary", "payment_reserve"}


class ProfileIn(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=160, required=False)
    legal_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    nit = serializers.CharField(max_length=20, required=False, allow_blank=True)
    municipality = serializers.CharField(max_length=80, required=False, allow_blank=True)
    lines = serializers.ListField(child=serializers.ChoiceField(list(LINES)), required=False)
    fiscal = serializers.DictField(child=serializers.CharField(max_length=20), required=False)
    policies = serializers.DictField(required=False)


@command(
    "profile",
    cap="org.write",
    body=ProfileIn,
    summary="Actualizar datos, responsabilidades y políticas",
    financial=False,
)
def profile(ctx, _, data):
    from modules.work.detectors import FISCAL_LABELS

    org = Organization.objects.get(pk=ctx.org.pk)
    if org.version != data["version"]:
        raise Conflict(
            "version_conflict", "Los datos de la empresa cambiaron desde que los abriste.", current_version=org.version
        )
    before = org_data(org)
    for key in ("name", "legal_name", "nit", "municipality", "lines"):
        if key in data:
            setattr(org, key, data[key])
    for key, value in data.get("fiscal", {}).items():
        if key not in FISCAL_LABELS or value not in (
            "yes",
            "no",
            "unknown",
            "ordinary",
            "simple",
            "special",
            "group1",
            "group2",
            "group3",
            "bimonthly",
            "quarterly",
        ):
            raise DomainError("bad_profile", "Ese dato fiscal no es válido.", fields={key: "Elige una opción."})
        org.fiscal_profile[key] = {
            "value": value,
            "confirmed_by": str(ctx.user),
            "confirmed_at": timezone.now().isoformat(),
        }
    if extra := set(data.get("policies", {})) - POLICIES:
        raise DomainError("bad_policy", f"Política desconocida: {', '.join(sorted(extra))}.")
    if data.get("policies"):
        require(ctx.membership, "member.write")
        org.policies.update(data["policies"])
    org.version += 1
    org.save()
    after = org_data(org)
    audit(
        "company.update",
        None,
        **{k: [str(before[k]), str(after[k])] for k in after if before[k] != after[k] and k != "version"},
    )
    return after


@query("members", cap="task.read", summary="Personas, perfiles y suplencias")
def members(ctx, request):
    full = can(ctx.membership, "member.write")
    rows = ctx.org.memberships.select_related("user").prefetch_related("grants").order_by("created_at")
    out = {
        "results": [
            {
                "id": m.pk,
                "user": m.user_id,
                "name": str(m.user),
                "username": m.user.username if full else "",
                "roles": m.roles,
                "active": m.active,
                "last_login": m.user.last_login if full else None,
                "grants": [
                    {"capability": g.capability, "allow": g.allow, "max_amount": g.max_amount} for g in m.grants.all()
                ]
                if full
                else [],
            }
            for m in rows
        ]
    }
    if full:
        out["capabilities"] = sorted(ALL_CAPS)
        out["role_capabilities"] = {k: sorted(v) for k, v in ROLE_CAPS.items()}
        out["delegations"] = [
            {
                "id": d.pk,
                "giver": str(d.giver.user),
                "receiver": str(d.receiver.user),
                "capability": d.capability,
                "start": d.start,
                "end": d.end,
                "max_amount": d.max_amount,
                "revoked": d.revoked,
            }
            for d in Delegation.objects.filter(org=ctx.org).select_related("giver__user", "receiver__user")
        ]
    return out


class GrantIn(serializers.Serializer):
    capability = serializers.ChoiceField(sorted(ALL_CAPS))
    allow = serializers.BooleanField(default=True)
    max_amount = Money(required=False, allow_null=True)


class MemberIn(serializers.Serializer):
    membership = serializers.UUIDField(required=False)
    display_name = serializers.CharField(max_length=80, required=False)
    username = serializers.RegexField(r"^[\w.@+-]{3,60}$", required=False)
    password = serializers.CharField(max_length=200, required=False)
    roles = serializers.ListField(child=serializers.ChoiceField(list(ROLES)))
    active = serializers.BooleanField(default=True)
    grants = GrantIn(many=True, required=False)


@command(
    "members/save",
    cap="member.write",
    body=MemberIn,
    summary="Agregar o cambiar una persona",
    financial=False,
    risky=True,
)
def member_save(ctx, _, data):
    if data.get("membership"):
        m = Membership.objects.filter(org=ctx.org, pk=data["membership"]).first()
        if m is None:
            raise NotFound()
        managers = [x for x in ctx.org.memberships.filter(active=True).exclude(pk=m.pk) if can(x, "member.write")]
        keeps = data["active"] and any("member.write" in ROLE_CAPS[r] for r in data["roles"])
        if not managers and not keeps:
            raise Conflict("last_manager", "Debe quedar al menos una persona que administre los accesos.")
        m.roles, m.active = data["roles"], data["active"]
        m.save()
        if not m.active and not m.user.memberships.filter(active=True).exists():
            _end_sessions(m.user)
    else:
        if not data.get("username") or not data.get("password"):
            raise DomainError(
                "member_data",
                "Escribe usuario y contraseña inicial.",
                fields={"username": "Completa el usuario.", "password": "Completa la contraseña."},
            )
        user = _new_user(data)
        m = Membership.objects.create(org=ctx.org, user=user, roles=data["roles"])
    if "grants" in data:
        m.grants.all().delete()
        Grant.objects.bulk_create(Grant(membership=m, **g) for g in data["grants"])
    audit(
        "member.save",
        None,
        member=str(m.user),
        roles=m.roles,
        active=m.active,
        grants=[g["capability"] for g in data.get("grants", [])],
    )
    return {"id": m.pk, "name": str(m.user), "roles": m.roles, "active": m.active}


class DelegationIn(serializers.Serializer):
    receiver = serializers.UUIDField()
    capability = serializers.ChoiceField(sorted(ALL_CAPS))
    max_amount = Money(required=False, allow_null=True)
    start = serializers.DateField()
    end = serializers.DateField()


@command(
    "delegations", cap="task.read", body=DelegationIn, summary="Dejar una suplencia con fechas y tope", financial=False
)
def delegate(ctx, _, data):
    receiver = Membership.objects.filter(org=ctx.org, pk=data.pop("receiver"), active=True).first()
    if receiver is None or receiver == ctx.membership:
        raise DomainError("bad_receiver", "Elige otra persona activa.", fields={"receiver": "Elige una persona."})
    own = (
        any(data["capability"] in ROLE_CAPS.get(r, ()) for r in ctx.membership.roles)
        or ctx.membership.grants.filter(capability=data["capability"], allow=True).exists()
    )
    if not own:
        raise DomainError("not_yours", "Solo puedes delegar un permiso propio.", status=403)
    if data["end"] < data["start"] or (data["end"] - data["start"]).days > 90:
        raise DomainError("bad_dates", "La suplencia dura máximo 90 días.", fields={"end": "Revisa la fecha final."})
    d = Delegation.objects.create(org=ctx.org, giver=ctx.membership, receiver=receiver, **data)
    audit("delegation.create", None, receiver=str(receiver.user), capability=d.capability, end=str(d.end))
    return {"id": d.pk}


class RevokeIn(serializers.Serializer):
    id = serializers.UUIDField()


@command("delegations/revoke", cap="task.read", body=RevokeIn, summary="Terminar una suplencia", financial=False)
def undelegate(ctx, _, data):
    d = Delegation.objects.filter(org=ctx.org, pk=data["id"]).first()
    if d is None or (d.giver_id != ctx.membership.pk and not can(ctx.membership, "member.write")):
        raise NotFound()
    d.revoked = True
    d.save()
    audit("delegation.revoke", None, receiver=str(d.receiver.user), capability=d.capability)
    return {"id": d.pk}


class PersonaView(OrgView):
    """Practice only: see the same company through another role."""

    def post(self, request, org_id):
        if not self.ctx.org.practice:
            raise NotFound()
        data = body(request, persona=serializers.UUIDField())
        if not Membership.objects.filter(org=self.ctx.org, pk=data["persona"], active=True).exists():
            raise NotFound()
        request.session["persona"] = str(data["persona"])
        return Response({"persona": str(data["persona"])})


class DraftView(OrgView):
    """Unfinished forms, saved on the server and visible only to their author."""

    def get(self, request, org_id, key):
        d = Draft.objects.filter(org=self.ctx.org, user=self.ctx.user, key=key).first()
        return Response({"data": d.data if d else None, "updated_at": d.updated_at if d else None})

    def put(self, request, org_id, key):
        if len(json.dumps(request.data)) > 200_000:
            raise DomainError("draft_too_big", "El borrador es demasiado grande.")
        d, _ = Draft.objects.update_or_create(
            org=self.ctx.org, user=self.ctx.user, key=key[:120], defaults={"data": request.data}
        )
        return Response({"updated_at": d.updated_at})

    def delete(self, request, org_id, key):
        Draft.objects.filter(org=self.ctx.org, user=self.ctx.user, key=key).delete()
        return Response({"updated_at": None})


@query("search", cap="task.read", summary="Buscar solo en lo que esta persona puede ver", params=("q",))
def search(ctx, request):
    q = normalize(request.query_params.get("q", ""))
    if len(q) < 2:
        return {"results": []}
    digits = q.replace(".", "").replace("$", "")
    out = []
    base = SearchEntry.objects.filter(org=ctx.org)
    hits = base
    for word in q.split():
        hits = hits.filter(text__contains=digits if word == q and digits.isdigit() else word)
    models = set(hits.values_list("model", flat=True).distinct())
    for r in RESOURCES.values():
        if r.model._meta.label_lower not in models or not can(ctx.membership, r.read):
            continue
        visible = r.queryset(ctx.org, ctx.membership).filter(
            pk__in=hits.filter(model=r.model._meta.label_lower).values("object_id")
        )
        out += [
            {"resource": r.name, "kind": r.singular, "id": o.pk, "label": str(o)}
            for o in visible.order_by("-created_at")[:5]
        ]
    return {"results": out[:40]}


@query(
    "audit/events",
    cap="audit.read",
    summary="Historial de decisiones",
    params=("object_type", "object_id", "operation", "since", "until", "page"),
)
def audit_events(ctx, request):
    p = request.query_params
    rows = audit_rows(ctx.org, p)
    page = max(1, int(p.get("page") or 1))
    return {
        "count": rows.count(),
        "page": page,
        "page_size": 50,
        "results": [event_data(e) for e in rows[(page - 1) * 50 : page * 50]],
    }


def audit_rows(org, p):
    rows = AuditEvent.objects.filter(org=org).order_by("-at", "-pk")
    for key, field in (
        ("object_type", "object_type"),
        ("object_id", "object_id"),
        ("operation", "operation__startswith"),
        ("since", "at__date__gte"),
        ("until", "at__date__lte"),
    ):
        if p.get(key):
            rows = rows.filter(**{field: p[key]})
    return rows


def event_data(e):
    return {
        "id": e.pk,
        "at": e.at,
        "actor": e.actor,
        "role": e.role,
        "operation": e.operation,
        "object_type": e.object_type,
        "object_id": e.object_id,
        "version": e.object_version,
        "reason": e.reason,
        "changes": e.changes,
        "origin": e.origin,
        "correlation_id": e.correlation_id,
    }


@query("history/<str:key>/<uuid:pk>", cap="task.read", summary="Historial de un registro que la persona puede ver")
def history(ctx, request, key, pk):
    from .api import find

    if key not in RESOURCES:
        raise NotFound()
    obj = find(key, ctx, pk)
    rows = AuditEvent.objects.filter(org=ctx.org, object_type=obj._meta.label_lower, object_id=str(obj.pk)).order_by(
        "at", "pk"
    )
    return {"results": [event_data(e) for e in rows]}


URLS += [path(f"{BASE}persona", PersonaView.as_view()), path(f"{BASE}drafts/<str:key>", DraftView.as_view())]
PUBLIC = [
    path("session", SessionView.as_view()),
    path("session/claim", ClaimView.as_view()),
    path("session/setup", SetupView.as_view()),
    path("session/signup", SignupView.as_view()),
    path("session/login", LoginView.as_view()),
    path("session/logout", LogoutView.as_view()),
    path("session/recover", RecoverView.as_view()),
    path("session/reauth", ReauthView.as_view()),
    path("session/account", AccountView.as_view()),
    path("session/others", SessionsView.as_view()),
    path("organizations", CompaniesView.as_view()),
]
