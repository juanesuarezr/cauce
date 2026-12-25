from core.models import Append, CostCenter, Organization, OrgModel, User
from core.money import MoneyField, ScaledDecimalField
from django.db import models
from django.db.models import Q


class Account(OrgModel):
    KINDS = [
        ("asset", "Activo"),
        ("liability", "Pasivo"),
        ("equity", "Patrimonio"),
        ("income", "Ingreso"),
        ("expense", "Gasto"),
        ("cost", "Costo"),
    ]
    code = models.CharField("Código", max_length=20)
    name = models.CharField("Nombre", max_length=120)
    kind = models.CharField("Clase", max_length=12, choices=KINDS)
    # Stable meaning used by posting rules ("customers", "vat_payable"...). One account per meaning.
    semantic = models.CharField("Uso en Cauce", max_length=40, blank=True)
    requires_project = models.BooleanField("Exige proyecto", default=False)
    requires_party = models.BooleanField("Exige tercero", default=False)
    active = models.BooleanField("Activa", default=True)
    search_fields = ("code", "name")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "code"], name="one_account_code"),
            models.UniqueConstraint(fields=["org", "semantic"], condition=~Q(semantic=""), name="one_account_semantic"),
        ]

    def __str__(self):
        return f"{self.code} · {self.name}"


class Period(OrgModel):
    year = models.PositiveSmallIntegerField("Año")
    month = models.PositiveSmallIntegerField("Mes")
    status = models.CharField(
        "Estado", max_length=10, choices=[("open", "Abierto"), ("closed", "Cerrado")], default="open"
    )
    steps = models.JSONField("Etapas", default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "year", "month"], name="one_period")]

    def __str__(self):
        months = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
        return f"{months[self.month - 1]} de {self.year}"


class ClosingSnapshot(models.Model):
    period = models.ForeignKey(Period, models.CASCADE, related_name="snapshots")
    number = models.PositiveSmallIntegerField()
    at = models.DateTimeField(auto_now_add=True)
    by = models.ForeignKey(User, models.SET_NULL, null=True)
    data = models.JSONField()
    digest = models.CharField(max_length=64)
    objects = Append.as_manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["period", "number"], name="one_snapshot_number")]


class JournalEntry(OrgModel):
    number = models.CharField("Comprobante", max_length=20)
    date = models.DateField("Fecha")
    memo = models.CharField("Concepto", max_length=300)
    period = models.ForeignKey(Period, models.PROTECT, verbose_name="Mes")
    source_model = models.CharField(max_length=60, blank=True)
    source_id = models.UUIDField(null=True)
    purpose = models.CharField(max_length=60)
    rule_version = models.CharField("Regla aplicada", max_length=40)
    approved_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+", verbose_name="Aprobó")
    reversal_of = models.OneToOneField(
        "self", models.PROTECT, null=True, related_name="reversed_by", verbose_name="Reversa a"
    )
    objects = Append.as_manager()
    search_fields = ("number", "memo")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "source_model", "source_id", "purpose"],
                condition=Q(source_id__isnull=False),
                name="one_entry_per_effect",
            )
        ]
        indexes = [models.Index(fields=["org", "date"])]

    def __str__(self):
        return f"{self.number} · {self.memo}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            Append._refuse(self)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        Append._refuse(self)


class JournalLine(models.Model):
    org = models.ForeignKey(Organization, models.CASCADE)
    entry = models.ForeignKey(JournalEntry, models.PROTECT, related_name="lines")
    date = models.DateField()
    account = models.ForeignKey(Account, models.PROTECT)
    debit = MoneyField(default=0)
    credit = MoneyField(default=0)
    party = models.ForeignKey("finance.Party", models.PROTECT, null=True)
    project = models.ForeignKey("projects.Project", models.PROTECT, null=True)
    cost_center = models.ForeignKey(CostCenter, models.PROTECT, null=True)
    order = models.ForeignKey("lab.ServiceOrder", models.PROTECT, null=True)
    memo = models.CharField(max_length=200, blank=True)
    currency = models.CharField(max_length=3, default="COP")
    original_amount = MoneyField(null=True)
    rate = ScaledDecimalField(null=True, places=6)
    objects = Append.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(Q(debit__gt=0) & Q(credit=0)) | (Q(credit__gt=0) & Q(debit=0)), name="one_positive_side"
            )
        ]
        indexes = [models.Index(fields=["org", "account", "date"]), models.Index(fields=["org", "project"])]

    def save(self, *args, **kwargs):
        if self.pk:
            Append._refuse(self)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        Append._refuse(self)


class Accrual(OrgModel):
    """Cost recognized before its invoice arrives. The invoice consumes it instead of adding a second cost."""

    party = models.ForeignKey("finance.Party", models.PROTECT, verbose_name="Proveedor")
    project = models.ForeignKey("projects.Project", models.PROTECT, null=True, blank=True, verbose_name="Proyecto")
    order = models.ForeignKey("lab.ServiceOrder", models.PROTECT, null=True, blank=True, verbose_name="Orden")
    date = models.DateField("Fecha del costo")
    amount = MoneyField("Valor estimado")
    reason = models.CharField("Por qué se estima", max_length=300)
    status = models.CharField(
        "Estado",
        max_length=12,
        choices=[("open", "Esperando factura"), ("consumed", "Factura recibida")],
        default="open",
    )
    search_fields = ("reason", "amount")

    def __str__(self):
        return f"Costo estimado de {self.party}"
