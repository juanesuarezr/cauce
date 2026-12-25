from datetime import date

from core.models import CostCenter, OrgModel, User
from core.money import MoneyField, ScaledDecimalField
from django.db import models
from django.db.models import Q

UNITS = [
    ("visit", "Visita"),
    ("campaign", "Campaña"),
    ("point", "Punto"),
    ("sample", "Muestra"),
    ("test", "Ensayo"),
    ("package", "Paquete"),
    ("report", "Informe"),
    ("extra", "Adicional"),
]
WATER = [
    ("drinking", "Agua potable"),
    ("waste", "Agua residual"),
    ("surface", "Agua superficial"),
    ("ground", "Agua subterránea"),
    ("rain", "Agua lluvia"),
    ("other", "Otra"),
]


class LabQuote(OrgModel):
    STATES = [("draft", "Borrador"), ("approved", "Aprobada por el cliente"), ("replaced", "Reemplazada")]
    number = models.CharField("Número", max_length=30)
    revision = models.PositiveSmallIntegerField("Versión", default=1)
    party = models.ForeignKey("finance.Party", models.PROTECT, verbose_name="Cliente")
    water_type = models.CharField("Tipo de agua", max_length=12, choices=WATER)
    points = models.PositiveSmallIntegerField("Número de puntos", default=1)
    days = models.PositiveSmallIntegerField("Jornadas", default=1)
    valid_until = models.DateField("Válida hasta", null=True, blank=True)
    conditions = models.TextField("Urgencias, transporte, reprogramación y repeticiones", blank=True)
    status = models.CharField("Estado", max_length=10, choices=STATES, default="draft")
    approval_evidence = models.CharField("Constancia de aprobación", max_length=300, blank=True)
    search_fields = ("number", "party__name")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "number", "revision"], name="one_lab_quote_revision")]

    def __str__(self):
        return f"Cotización {self.number} v{self.revision} · {self.party}"


class LabQuoteLine(OrgModel):
    quote = models.ForeignKey(LabQuote, models.CASCADE, related_name="lines", verbose_name="Cotización")
    concept = models.CharField("Concepto o parámetro", max_length=200)
    unit = models.CharField("Unidad de cobro", max_length=10, choices=UNITS)
    quantity = ScaledDecimalField("Cantidad", places=6)
    price = MoneyField("Precio por unidad", default=0)
    package = models.ForeignKey(
        "self", models.CASCADE, null=True, blank=True, related_name="included", verbose_name="Incluido en el paquete"
    )
    capability = models.CharField(
        "Quién lo puede hacer",
        max_length=12,
        choices=[
            ("unknown", "Por revisar con calidad"),
            ("own", "Alcance propio verificado"),
            ("outsourced", "Se subcontrata"),
            ("no", "No se puede ofrecer"),
        ],
        default="unknown",
    )
    capability_evidence = models.CharField("Soporte del alcance", max_length=300, blank=True)

    def __str__(self):
        return self.concept


class ServiceOrder(OrgModel):
    KINDS = [
        ("external", "Cliente externo"),
        ("internal", "Proyecto de nuestra empresa (mismo NIT)"),
        ("related", "Otra entidad o consorcio"),
    ]
    STATES = [
        ("open", "Abierta"),
        ("field", "En campo"),
        ("lab", "En laboratorio"),
        ("reported", "Con informe entregado"),
        ("settled", "Liquidada"),
        ("cancelled", "Cancelada"),
    ]
    number = models.CharField("Número", max_length=30)
    kind = models.CharField("¿Quién pagará este trabajo?", max_length=10, choices=KINDS)
    party = models.ForeignKey("finance.Party", models.PROTECT, null=True, blank=True, verbose_name="Quién paga")
    final_customer = models.CharField("Cliente final", max_length=200, blank=True)
    project = models.ForeignKey(
        "projects.Project",
        models.PROTECT,
        null=True,
        blank=True,
        related_name="lab_orders",
        verbose_name="Proyecto que asume el costo",
    )
    quote = models.ForeignKey(LabQuote, models.PROTECT, null=True, blank=True, verbose_name="Cotización aprobada")
    cost_center = models.ForeignKey(CostCenter, models.PROTECT, null=True, blank=True, verbose_name="Centro de costo")
    contract_ref = models.CharField("Contrato u orden del cliente", max_length=120, blank=True)
    municipality = models.CharField("Municipio del muestreo", max_length=80, blank=True)
    water_type = models.CharField("Tipo de agua", max_length=12, choices=WATER, default="other")
    date = models.DateField("Fecha", default=date.today)
    due_date = models.DateField("Fecha de entrega", null=True, blank=True)
    budget = MoneyField("Costo previsto", null=True, blank=True)
    credit_days = models.PositiveSmallIntegerField("Días de crédito", default=30)
    approval_evidence = models.CharField("Constancia de aprobación", max_length=300, blank=True)
    acceptance_required = models.BooleanField("El cobro exige aceptación del cliente", default=False)
    accepted_at = models.DateField("Fecha de aceptación", null=True, blank=True)
    status = models.CharField("Estado", max_length=10, choices=STATES, default="open")
    transferred = MoneyField("Costo llevado al proyecto", default=0)
    external_id = models.CharField("Código en otro sistema de laboratorio", max_length=80, blank=True)
    search_fields = ("number", "party__name", "project__name", "contract_ref", "external_id")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "number"], name="one_order_number"),
            models.CheckConstraint(
                condition=(Q(kind="internal") & Q(project__isnull=False))
                | (~Q(kind="internal") & Q(party__isnull=False)),
                name="order_has_payer",
            ),
        ]

    def __str__(self):
        return f"Orden {self.number} · {self.project if self.kind == 'internal' else self.party}"


class Campaign(OrgModel):
    name = models.CharField("Nombre de la salida", max_length=160)
    date = models.DateField("Fecha")
    route = models.CharField("Ruta", max_length=200, blank=True)
    responsible = models.CharField("Responsable de campo", max_length=120, blank=True)
    vehicle = models.CharField("Vehículo", max_length=80, blank=True)
    custody = models.CharField("Número de la cadena de custodia", max_length=80, blank=True)
    orders = models.ManyToManyField(ServiceOrder, related_name="campaigns", verbose_name="Órdenes que atiende")
    budget = MoneyField("Gasto previsto", null=True, blank=True)
    done = models.BooleanField("Terminada", default=False)
    search_fields = ("name", "route", "custody")

    def __str__(self):
        return self.name


class Sample(OrgModel):
    STATES = [
        ("pending", "Por recibir"),
        ("accepted", "Aceptada"),
        ("rejected", "Rechazada"),
        ("missing", "No recibida"),
    ]
    order = models.ForeignKey(ServiceOrder, models.CASCADE, related_name="samples", verbose_name="Orden")
    campaign = models.ForeignKey(
        Campaign, models.PROTECT, null=True, blank=True, related_name="samples", verbose_name="Salida de campo"
    )
    code = models.CharField("Código de la muestra", max_length=60)
    point = models.CharField("Punto de muestreo", max_length=160, blank=True)
    status = models.CharField("Estado informado por el técnico", max_length=10, choices=STATES, default="pending")
    received_at = models.DateTimeField("Recepción", null=True, blank=True)
    received_by = models.CharField("Recibió", max_length=120, blank=True)
    exception = models.CharField("Motivo de la novedad", max_length=300, blank=True)
    decision = models.CharField(
        "Qué se decidió",
        max_length=16,
        blank=True,
        choices=[
            ("repeat_us", "Repetir, asumimos el costo"),
            ("repeat_client", "Repetir, paga el cliente"),
            ("cancel", "No repetir"),
        ],
    )
    decision_note = models.CharField("Sustento de la decisión", max_length=300, blank=True)
    search_fields = ("code", "point", "order__number")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "code"], name="one_sample_code")]

    def __str__(self):
        return self.code


class ServiceItem(OrgModel):
    """One commercial concept followed from quote to billing. Quantities are commercial, never results."""

    order = models.ForeignKey(ServiceOrder, models.CASCADE, related_name="items", verbose_name="Orden")
    concept = models.CharField("Concepto o parámetro", max_length=200)
    unit = models.CharField("Unidad de cobro", max_length=10, choices=UNITS)
    package = models.ForeignKey(
        "self", models.CASCADE, null=True, blank=True, related_name="included", verbose_name="Incluido en el paquete"
    )
    price = MoneyField("Precio por unidad", default=0)
    quoted = ScaledDecimalField("Cotizado", places=6, default=0)
    authorized = ScaledDecimalField("Autorizado", places=6, default=0)
    received = ScaledDecimalField("Recibido", places=6, default=0)
    processed = ScaledDecimalField("Procesado", places=6, default=0)
    outsourced = ScaledDecimalField("Enviado a un tercero", places=6, default=0)
    reported = ScaledDecimalField("Reportado", places=6, default=0)

    def __str__(self):
        return self.concept


class Occurrence(OrgModel):
    KINDS = [
        ("control", "Control de calidad interno"),
        ("repeat", "Repetición asumida por el laboratorio"),
        ("extra", "Ampliación pedida por el cliente"),
        ("disputed", "Cobro en disputa"),
    ]
    DECISIONS = [
        ("pending", "Por decidir"),
        ("absorb", "La empresa asume el costo"),
        ("charge", "El cliente aprobó el cobro"),
    ]
    order = models.ForeignKey(ServiceOrder, models.CASCADE, related_name="occurrences", verbose_name="Orden")
    kind = models.CharField("Qué pasó", max_length=10, choices=KINDS)
    description = models.CharField("Descripción", max_length=300)
    quantity = ScaledDecimalField("Cantidad", places=6, default=1)
    cost = MoneyField("Costo", null=True, blank=True)
    price = MoneyField("Precio acordado por unidad", default=0)
    decision = models.CharField("Decisión sobre el cobro", max_length=10, choices=DECISIONS, default="pending")
    evidence = models.CharField("Aprobación del cliente (quién, cuándo y cómo)", max_length=300, blank=True)
    decided_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+", verbose_name="Decidió")
    search_fields = ("description", "order__number")

    def __str__(self):
        return f"{self.get_kind_display()} · {self.description}"


class ReportVersion(OrgModel):
    order = models.ForeignKey(ServiceOrder, models.CASCADE, related_name="reports", verbose_name="Orden")
    number = models.PositiveSmallIntegerField("Versión", default=1)
    code = models.CharField("Código del informe", max_length=60)
    samples = models.ManyToManyField(Sample, blank=True, related_name="reports", verbose_name="Muestras")
    authorized_by = models.CharField("Quién lo autorizó técnicamente", max_length=120, blank=True)
    released_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+")
    delivered_at = models.DateField("Fecha de entrega", null=True, blank=True)
    delivery_proof = models.CharField("Constancia de entrega", max_length=300, blank=True)
    change_reason = models.CharField("Motivo de la nueva versión", max_length=300, blank=True)
    status = models.CharField(
        "Estado",
        max_length=10,
        choices=[("draft", "Por autorizar"), ("current", "Vigente"), ("replaced", "Reemplazado")],
        default="draft",
    )
    search_fields = ("code", "order__number")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["order", "number"], name="one_report_version")]

    def __str__(self):
        return f"Informe {self.code} v{self.number}"


CATEGORIES = [
    ("field", "Campo"),
    ("staff", "Personal de laboratorio"),
    ("supplies", "Insumos"),
    ("third", "Terceros"),
    ("quality", "Calidad adicional"),
    ("equipment", "Uso de equipos"),
    ("indirect", "Indirectos"),
]


class OrderCost(OrgModel):
    """One traceable addend of an order's cost. A null amount means the value is still unknown."""

    order = models.ForeignKey(ServiceOrder, models.CASCADE, related_name="costs", verbose_name="Orden")
    category = models.CharField("Tipo de costo", max_length=10, choices=CATEGORIES)
    description = models.CharField("Descripción", max_length=300)
    amount = MoneyField("Valor (vacío si aún no se conoce)", null=True, blank=True)
    date = models.DateField("Fecha", default=date.today)
    source_model = models.CharField(max_length=60, blank=True)
    source_id = models.UUIDField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["order", "source_model", "source_id"],
                condition=Q(source_id__isnull=False),
                name="one_cost_per_source",
            )
        ]

    def __str__(self):
        return f"{self.get_category_display()} · {self.description}"


class BillableUnit(OrgModel):
    order = models.ForeignKey(ServiceOrder, models.CASCADE, related_name="units", verbose_name="Orden")
    item = models.OneToOneField(ServiceItem, models.PROTECT, null=True)
    occurrence = models.OneToOneField(Occurrence, models.PROTECT, null=True)
    description = models.CharField(max_length=300)
    billed = ScaledDecimalField(places=6, default=0)

    def __str__(self):
        return self.description


class ChargeAllocation(models.Model):
    unit = models.ForeignKey(BillableUnit, models.PROTECT, related_name="charges")
    invoice = models.ForeignKey("finance.Invoice", models.PROTECT, related_name="lab_charges")
    quantity = ScaledDecimalField(places=6)
    amount = MoneyField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["unit", "invoice"], name="one_charge_per_invoice")]


class AllocationBatch(OrgModel):
    """Shared cost split once among orders, projects or cost centers."""

    name = models.CharField("Costo compartido", max_length=200)
    category = models.CharField("Tipo de costo", max_length=10, choices=CATEGORIES)
    amount = MoneyField("Valor total")
    basis = models.CharField("Criterio de reparto", max_length=200)
    basis_version = models.CharField("Versión del criterio", max_length=40, default="1")
    date = models.DateField("Fecha", default=date.today)
    source_key = models.CharField("Identificador del costo repartido", max_length=160)
    account = models.ForeignKey(
        "ledger.Account", models.PROTECT, null=True, blank=True, verbose_name="Cuenta donde está el costo"
    )
    search_fields = ("name", "source_key", "amount")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "source_key"], name="one_allocation_per_cost")]

    def __str__(self):
        return self.name


class AllocationLine(models.Model):
    batch = models.ForeignKey(AllocationBatch, models.CASCADE, related_name="lines")
    order = models.ForeignKey(ServiceOrder, models.PROTECT, null=True)
    project = models.ForeignKey("projects.Project", models.PROTECT, null=True)
    cost_center = models.ForeignKey(CostCenter, models.PROTECT, null=True)
    weight = ScaledDecimalField(places=6)
    amount = MoneyField()
