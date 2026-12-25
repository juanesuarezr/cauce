import unicodedata
import uuid

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from .context import current
from .errors import Conflict
from .money import MoneyField


def normalize(text) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    return " ".join(text.split())


class User(AbstractUser):
    display_name = models.CharField("Nombre visible", max_length=80, blank=True)
    recovery_hash = models.CharField(max_length=256, blank=True)
    detail_level = models.CharField(
        max_length=10, choices=[("guided", "Guiado"), ("advanced", "Avanzado")], default="guided"
    )

    def __str__(self):
        return self.display_name or self.username

    @property
    def visitor(self):
        """Someone trying the hosted service without an account. They and their company are temporary."""
        return self.username.startswith("demo-")

    @property
    def idle_minutes(self):
        return settings.IDLE_MINUTES if self.visitor or not settings.DEMO else settings.ACCOUNT_IDLE_MINUTES


class Organization(models.Model):
    MODES = [("real", "Empresa"), ("practice", "Práctica")]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField("Nombre de la empresa", max_length=160)
    legal_name = models.CharField("Razón social", max_length=200, blank=True)
    nit = models.CharField("NIT", max_length=20, blank=True)
    mode = models.CharField(max_length=10, choices=MODES, default="real")
    lines = models.JSONField("Líneas de trabajo", default=list)
    municipality = models.CharField("Municipio principal", max_length=80, blank=True)
    # {"vat": {"value": "yes|no|unknown", "confirmed_by": "...", "confirmed_at": "..."}}
    fiscal_profile = models.JSONField("Perfil fiscal", default=dict)
    policies = models.JSONField("Políticas", default=dict)
    currency = models.CharField(max_length=3, default="COP")
    created_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=1)

    def __str__(self):
        return self.name

    @property
    def practice(self):
        return self.mode == "practice"

    def fiscal(self, key):
        return (self.fiscal_profile.get(key) or {}).get("value", "unknown")


class Membership(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey(Organization, models.CASCADE, related_name="memberships")
    user = models.ForeignKey(User, models.PROTECT, related_name="memberships")
    roles = models.JSONField("Perfiles", default=list)
    active = models.BooleanField("Activo", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "user"], name="one_membership_per_user")]


class Grant(models.Model):
    membership = models.ForeignKey(Membership, models.CASCADE, related_name="grants")
    capability = models.CharField(max_length=60)
    allow = models.BooleanField(default=True)
    max_amount = MoneyField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["membership", "capability"], name="one_grant_per_cap")]


class Delegation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey(Organization, models.CASCADE)
    giver = models.ForeignKey(Membership, models.CASCADE, related_name="given")
    receiver = models.ForeignKey(Membership, models.CASCADE, related_name="received")
    capability = models.CharField(max_length=60)
    max_amount = MoneyField(null=True, blank=True)
    start = models.DateField()
    end = models.DateField()
    revoked = models.BooleanField(default=False)


class OrgModel(models.Model):
    """Company-owned record: opaque id, tenant, optimistic version and search index."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey(Organization, models.CASCADE, related_name="+")
    version = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField("Creado", auto_now_add=True)
    updated_at = models.DateTimeField("Actualizado", auto_now=True)
    created_by = models.ForeignKey(User, models.SET_NULL, null=True, editable=False, related_name="+")

    search_fields: tuple[str, ...] = ()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self._check_tenant()
        if self._state.adding:
            self.created_by = self.created_by or current().user
            super().save(*args, **kwargs)
        else:
            seen = self.version
            changed = type(self).objects.filter(pk=self.pk, version=seen).update(version=seen + 1)
            if not changed:
                raise Conflict(
                    "version_conflict",
                    "Otra persona cambió este registro mientras lo editabas.",
                    next_action="Compara los cambios y vuelve a guardar.",
                    current_version=type(self).objects.filter(pk=self.pk).values_list("version", flat=True).first(),
                )
            self.version = seen + 1
            super().save(*args, **kwargs)
        if self.search_fields:
            index(self)

    def _check_tenant(self):
        for f in self._meta.concrete_fields:
            if f.name == "org" or not f.is_relation or not issubclass(f.related_model, OrgModel):
                continue
            if getattr(self, f.attname) is None:
                continue
            if getattr(self, f.name).org_id != self.org_id:
                raise Conflict("cross_company", "Los registros enlazados deben ser de la misma empresa.")


class SearchEntry(models.Model):
    org = models.ForeignKey(Organization, models.CASCADE)
    model = models.CharField(max_length=60)
    object_id = models.UUIDField()
    title = models.CharField(max_length=200)
    text = models.TextField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["model", "object_id"], name="one_search_entry")]
        indexes = [models.Index(fields=["org", "model"])]


def search_text(obj) -> str:
    parts = []
    for name in obj.search_fields:
        value = obj
        for attr in name.split("__"):
            value = getattr(value, attr, None)
        if value not in (None, ""):
            parts.append(normalize(value))
            if name in ("total", "amount"):
                parts.append(str(int(value)))
    return " ".join(parts)


def index(obj):
    SearchEntry.objects.update_or_create(
        model=obj._meta.label_lower,
        object_id=obj.pk,
        defaults={"org_id": obj.org_id, "title": str(obj)[:200], "text": search_text(obj)},
    )


class Append(models.QuerySet):
    """Append-only rows: the ORM refuses to change them once written."""

    def _refuse(self, *args, **kwargs):
        raise Conflict("append_only", "Este registro no se puede modificar. Registra una corrección.")

    update = delete = bulk_update = _refuse


class AuditEvent(models.Model):
    org = models.ForeignKey(Organization, models.CASCADE, null=True)
    at = models.DateTimeField(default=timezone.now)
    actor = models.CharField(max_length=80)
    actor_id = models.BigIntegerField(null=True)
    role = models.CharField(max_length=200, blank=True)
    operation = models.CharField(max_length=80)
    object_type = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    object_version = models.PositiveIntegerField(null=True)
    reason = models.TextField(blank=True)
    changes = models.JSONField(default=dict)
    origin = models.CharField(max_length=20)
    correlation_id = models.CharField(max_length=32)

    objects = Append.as_manager()

    class Meta:
        indexes = [models.Index(fields=["org", "object_type", "object_id"]), models.Index(fields=["org", "at"])]

    def save(self, *args, **kwargs):
        if self.pk:
            Append._refuse(self)
        super().save(*args, **kwargs)


SENSITIVE = {"account_number", "salary", "recovery_hash", "password", "health_note", "holder_id"}


def audit(operation, obj=None, *, reason="", org=None, **changes):
    ctx = current()
    AuditEvent.objects.create(
        org=org or ctx.org,
        actor=str(ctx.user or "Cauce"),
        actor_id=getattr(ctx.user, "pk", None),
        role=", ".join(getattr(ctx.membership, "roles", []) or []),
        operation=operation,
        object_type=obj._meta.label_lower if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        object_version=getattr(obj, "version", None),
        reason=reason or "",
        changes={k: "(protegido)" if k in SENSITIVE else v for k, v in changes.items()},
        origin=ctx.origin,
        correlation_id=ctx.correlation_id,
    )


class IdempotencyKey(models.Model):
    org = models.ForeignKey(Organization, models.CASCADE)
    key = models.CharField(max_length=80)
    request_hash = models.CharField(max_length=64)
    status = models.PositiveSmallIntegerField()
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "key"], name="one_idempotency_key")]


class Job(models.Model):
    """Durable queue. Domain events and heavy work share it; `key` makes delivery idempotent."""

    STATES = [(s, s) for s in ("queued", "running", "done", "failed", "held")]
    org = models.ForeignKey(Organization, models.CASCADE)
    kind = models.CharField(max_length=60)
    key = models.CharField(max_length=160)
    payload = models.JSONField(default=dict)
    state = models.CharField(max_length=10, choices=STATES, default="queued")
    attempts = models.PositiveSmallIntegerField(default=0)
    run_after = models.DateTimeField(default=timezone.now)
    lease_until = models.DateTimeField(null=True)
    error = models.TextField(blank=True)
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "key"], name="one_job_per_key")]
        indexes = [models.Index(fields=["state", "run_after"])]


class InboxEvent(models.Model):
    org = models.ForeignKey(Organization, models.CASCADE)
    provider = models.CharField(max_length=40)
    external_id = models.CharField(max_length=120)
    payload = models.JSONField(default=dict)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "provider", "external_id"], name="one_inbox_event")]


class Counter(models.Model):
    org = models.ForeignKey(Organization, models.CASCADE)
    name = models.CharField(max_length=40)
    value = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "name"], name="one_counter")]


def next_number(org, name, prefix="") -> str:
    """Callers run inside a command transaction, which serializes writers per company."""
    counter, _ = Counter.objects.get_or_create(org=org, name=name)
    counter.value += 1
    counter.save()
    return f"{prefix}{counter.value:04d}"


class Draft(models.Model):
    org = models.ForeignKey(Organization, models.CASCADE)
    user = models.ForeignKey(User, models.CASCADE)
    key = models.CharField(max_length=120)
    data = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "user", "key"], name="one_draft")]


class Connection(models.Model):
    """An assistant (ChatGPT or Claude) that a person allowed to act for them in one company. Deleting it ends it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey(Organization, models.CASCADE)
    user = models.ForeignKey(User, models.CASCADE)
    persona = models.CharField(max_length=36, blank=True)
    name = models.CharField(max_length=80)
    write = models.BooleanField(default=False)
    pending = models.BooleanField(default=True)  # until its one-time code is exchanged
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True)


class Site(OrgModel):
    name = models.CharField("Nombre de la sede", max_length=120)
    municipality = models.CharField("Municipio", max_length=80)
    address = models.CharField("Dirección", max_length=200, blank=True)
    local_registry = models.CharField("Registro tributario local", max_length=60, blank=True)
    active = models.BooleanField("Activa", default=True)
    search_fields = ("name", "municipality")

    def __str__(self):
        return self.name


class CostCenter(OrgModel):
    LINES = [
        ("hydraulic", "Hidráulica"),
        ("environmental", "Ambiental"),
        ("supervision", "Interventoría"),
        ("lab", "Laboratorio"),
        ("admin", "Administración"),
        ("other", "Otra"),
    ]
    code = models.CharField("Código", max_length=20)
    name = models.CharField("Nombre", max_length=120)
    line = models.CharField("Línea de negocio", max_length=20, choices=LINES, default="other")
    active = models.BooleanField("Activo", default=True)
    search_fields = ("code", "name")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "code"], name="one_cost_center_code")]

    def __str__(self):
        return f"{self.code} · {self.name}"


class LoginFailure(models.Model):
    username = models.CharField(max_length=150, db_index=True)
    at = models.DateTimeField(auto_now_add=True)
