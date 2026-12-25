from datetime import date
from decimal import Decimal

from core.models import CostCenter, OrgModel, User
from core.money import ZERO, MoneyField, ScaledDecimalField
from django.db import models
from django.db.models import Sum


class Opportunity(OrgModel):
    STATES = [
        ("open", "En preparación"),
        ("sent", "Presentada"),
        ("won", "Ganada"),
        ("lost", "Perdida"),
        ("dropped", "No presentada"),
    ]
    name = models.CharField("Nombre de la oportunidad", max_length=200)
    party = models.ForeignKey("finance.Party", models.PROTECT, verbose_name="Cliente o entidad")
    responsible = models.ForeignKey(User, models.SET_NULL, null=True, blank=True, verbose_name="Responsable")
    modality = models.CharField("Modalidad o proceso", max_length=120, blank=True)
    payment_form = models.CharField("Cómo se paga el servicio", max_length=200, blank=True)
    deadline = models.DateField("Fecha límite")
    probability = models.PositiveSmallIntegerField("Probabilidad (%)", null=True, blank=True)
    status = models.CharField("Estado", max_length=10, choices=STATES, default="open")
    # [{"name": "...", "kind": "document|signature|experience|index", "done": false, "note": ""}]
    requirements = models.JSONField("Requisitos del proceso", default=list, blank=True)
    financials = models.JSONField("Cifras para indicadores", default=dict, blank=True)
    search_fields = ("name", "party__name", "modality")

    def __str__(self):
        return self.name


class OfferVersion(OrgModel):
    STATES = [
        ("draft", "Borrador"),
        ("approved", "Aprobada"),
        ("replaced", "Reemplazada"),
        ("converted", "Convertida en contrato"),
    ]
    opportunity = models.ForeignKey(Opportunity, models.CASCADE, related_name="offers", verbose_name="Oportunidad")
    number = models.PositiveSmallIntegerField("Versión", default=1)
    factor = ScaledDecimalField("Factor multiplicador", places=6, default=1)
    factor_covers = models.JSONField("Qué cubre el factor", default=list, blank=True)
    margin = ScaledDecimalField("Utilidad sobre el costo (%)", places=6, default=0)
    vat = MoneyField("IVA informado", default=0)
    status = models.CharField("Estado", max_length=10, choices=STATES, default="draft")
    notes = models.TextField("Notas", blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["opportunity", "number"], name="one_offer_number")]

    def __str__(self):
        return f"{self.opportunity} · versión {self.number}"


class OfferLine(OrgModel):
    KINDS = [
        ("staff", "Personal"),
        ("subcontract", "Terceros"),
        ("travel", "Desplazamientos"),
        ("supplies", "Insumos"),
        ("lab", "Laboratorio"),
        ("benefits", "Prestaciones y aportes"),
        ("indirect", "Costos indirectos"),
        ("policy", "Pólizas"),
        ("financing", "Financiación"),
        ("taxes", "Impuestos y estampillas"),
        ("reimbursable", "Gasto reembolsable"),
    ]
    offer = models.ForeignKey(OfferVersion, models.CASCADE, related_name="lines", verbose_name="Versión")
    kind = models.CharField("Componente", max_length=14, choices=KINDS)
    description = models.CharField("Descripción", max_length=200)
    quantity = ScaledDecimalField("Cantidad o personas", places=6, default=1)
    rate = MoneyField("Tarifa")
    dedication = ScaledDecimalField("Dedicación (%)", places=6, default=100)
    periods = ScaledDecimalField("Meses o periodos", places=6, default=1)
    unit = models.CharField("Unidad", max_length=30, blank=True)
    source = models.CharField("Fuente de la tarifa", max_length=200, blank=True)

    def __str__(self):
        return self.description


class Project(OrgModel):
    STATES = [
        ("planned", "Por iniciar"),
        ("active", "En ejecución"),
        ("suspended", "Suspendido"),
        ("finished", "Terminado"),
        ("settled", "Liquidado"),
    ]
    BILLING = [
        ("fixed", "Precio global"),
        ("unit", "Por unidad"),
        ("product", "Por producto"),
        ("dedication", "Por dedicación"),
        ("hours", "Por horas"),
        ("mixed", "Combinado"),
    ]
    code = models.CharField("Código", max_length=30)
    name = models.CharField("Nombre", max_length=200)
    party = models.ForeignKey("finance.Party", models.PROTECT, verbose_name="Cliente")
    municipality = models.CharField("Municipio de ejecución", max_length=80, blank=True)
    cost_center = models.ForeignKey(CostCenter, models.PROTECT, null=True, blank=True, verbose_name="Centro de costo")
    director = models.ForeignKey(
        User, models.SET_NULL, null=True, blank=True, related_name="directs", verbose_name="Dirección"
    )
    team = models.ManyToManyField(User, blank=True, related_name="works_on", verbose_name="Equipo autorizado")
    status = models.CharField("Estado", max_length=10, choices=STATES, default="active")
    contract_number = models.CharField("Número del contrato", max_length=80, blank=True)
    billing = models.CharField("Forma de cobro", max_length=12, choices=BILLING, default="fixed")
    start = models.DateField("Fecha de inicio", null=True, blank=True)
    end = models.DateField("Fecha de terminación", null=True, blank=True)
    supervisor = models.CharField("Supervisor o interventor del cliente", max_length=120, blank=True)
    guarantee_rate = ScaledDecimalField("Garantía retenida (%)", places=6, default=0)
    guarantee_terms = models.CharField("Condición para devolver la garantía", max_length=300, blank=True)
    advance_rate = ScaledDecimalField("Anticipo que se descuenta en cada acta (%)", places=6, default=0)
    payment_days = models.PositiveSmallIntegerField("Días para pagar", default=30)
    budget = models.JSONField(default=dict)
    offer = models.OneToOneField(OfferVersion, models.PROTECT, null=True, blank=True)
    estimate_to_complete = MoneyField("Costo que falta para terminar (sin compromisos)", null=True, blank=True)
    estimate_note = models.CharField("Sustento de esa estimación", max_length=300, blank=True)
    search_fields = ("code", "name", "party__name", "contract_number", "municipality")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "code"], name="one_project_code")]

    def __str__(self):
        return f"{self.code} · {self.name}"

    @property
    def contract_value(self):
        """Only signed changes move the cap."""
        return self.changes.filter(status="approved").aggregate(s=Sum("value"))["s"] or ZERO

    @property
    def claimed(self):
        return self.claims.exclude(status__in=["draft", "rejected"]).aggregate(s=Sum("subtotal"))["s"] or ZERO


class ContractVersion(OrgModel):
    KINDS = [
        ("initial", "Contrato inicial"),
        ("addition", "Adición"),
        ("reduction", "Reducción"),
        ("extension", "Prórroga"),
        ("suspension", "Suspensión"),
        ("restart", "Reinicio"),
        ("adjustment", "Reajuste"),
        ("extra", "Trabajo extra sin autorizar"),
    ]
    project = models.ForeignKey(Project, models.CASCADE, related_name="changes", verbose_name="Proyecto")
    kind = models.CharField("Tipo de cambio", max_length=12, choices=KINDS)
    value = MoneyField("Cambio en el valor (antes de IVA)", default=0)
    new_end = models.DateField("Nueva fecha de terminación", null=True, blank=True)
    effective = models.DateField("Vigente desde", default=date.today)
    description = models.CharField("Descripción", max_length=300, blank=True)
    status = models.CharField(
        "Estado", max_length=10, choices=[("draft", "Sin firmar"), ("approved", "Firmado")], default="draft"
    )
    approved_by = models.ForeignKey(
        User, models.SET_NULL, null=True, related_name="+", verbose_name="Registró la firma"
    )
    search_fields = ("description", "project__name")

    def __str__(self):
        return f"{self.get_kind_display()} · {self.project.code}"


class Milestone(OrgModel):
    project = models.ForeignKey(Project, models.CASCADE, related_name="milestones", verbose_name="Proyecto")
    name = models.CharField("Entregable o hito", max_length=200)
    due_date = models.DateField("Fecha prevista")
    billing_percent = ScaledDecimalField("Porcentaje de cobro", places=6, default=0)
    requirements = models.CharField("Requisitos de aceptación", max_length=500, blank=True)
    done_at = models.DateField("Fecha de entrega", null=True, blank=True)
    accepted_at = models.DateField("Fecha de aceptación del cliente", null=True, blank=True)
    observations = models.CharField("Observaciones del cliente", max_length=500, blank=True)
    search_fields = ("name", "project__name")

    def __str__(self):
        return f"{self.name} · {self.project.code}"


class ProgressClaim(OrgModel):
    STATES = [
        ("draft", "Borrador"),
        ("review", "Por validar"),
        ("approved", "Aprobada"),
        ("accepted", "Aceptada por el cliente"),
        ("rejected", "Devuelta"),
    ]
    project = models.ForeignKey(Project, models.PROTECT, related_name="claims", verbose_name="Proyecto")
    number = models.PositiveSmallIntegerField("Acta número", default=1)
    start = models.DateField("Desde")
    end = models.DateField("Hasta")
    subtotal = MoneyField("Valor del acta antes de IVA", default=0)
    vat = MoneyField("IVA informado", default=0)
    vat_basis = models.CharField("Sustento del IVA", max_length=300, blank=True)
    advance_amount = MoneyField("Anticipo que se descuenta", default=0)
    advance = models.ForeignKey("finance.Advance", models.PROTECT, null=True, blank=True, verbose_name="Anticipo")
    guarantee = MoneyField("Garantía que retiene el cliente", default=0)
    income_withholding = MoneyField("Retención de renta esperada", default=0)
    municipal_withholding = MoneyField("Retención de ICA esperada", default=0)
    withholding_support = models.CharField("Sustento de las retenciones", max_length=300, blank=True)
    status = models.CharField("Estado", max_length=10, choices=STATES, default="draft")
    submitted_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+")
    acceptance_note = models.CharField("Constancia de aceptación", max_length=300, blank=True)
    accepted_at = models.DateField("Fecha de aceptación", null=True, blank=True)
    search_fields = ("project__name", "project__code", "subtotal")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "number"], name="one_claim_number")]

    def __str__(self):
        return f"Acta {self.number} · {self.project.code}"

    @property
    def expected_cash(self):
        return (
            self.subtotal
            + self.vat
            - self.advance_amount
            - self.guarantee
            - self.income_withholding
            - self.municipal_withholding
        )


class ContractItem(OrgModel):
    project = models.ForeignKey(Project, models.CASCADE, related_name="items", verbose_name="Proyecto")
    description = models.CharField("Concepto contratado", max_length=200)
    unit = models.CharField("Unidad", max_length=30, default="global")
    quantity = ScaledDecimalField("Cantidad contratada", places=6, default=1)
    rate = MoneyField("Tarifa")

    def __str__(self):
        return self.description


class ClaimLine(models.Model):
    claim = models.ForeignKey(ProgressClaim, models.CASCADE, related_name="lines")
    item = models.ForeignKey(ContractItem, models.PROTECT, null=True)
    description = models.CharField(max_length=200)
    previous = ScaledDecimalField(places=6, default=0)
    quantity = ScaledDecimalField(places=6)
    rate = MoneyField()
    amount = MoneyField()


class TimeEntry(OrgModel):
    KINDS = [("billable", "Cobrable"), ("admin", "Administrativa"), ("rework", "Reproceso")]
    person = models.ForeignKey("finance.Party", models.PROTECT, verbose_name="Persona")
    project = models.ForeignKey(Project, models.PROTECT, verbose_name="Proyecto")
    week = models.DateField("Semana (cualquier día)")
    phase = models.CharField("Fase", max_length=80, blank=True)
    hours = ScaledDecimalField("Horas", places=6)
    kind = models.CharField("Tipo", max_length=10, choices=KINDS, default="billable")
    note = models.CharField("En qué trabajó", max_length=300, blank=True)
    approved = models.BooleanField("Aprobada", default=False)
    search_fields = ("person__name", "project__name", "phase")

    def __str__(self):
        return f"{self.person} · {self.hours.normalize():f} h"


class StaffAssignment(OrgModel):
    project = models.ForeignKey(Project, models.CASCADE, related_name="staff", verbose_name="Proyecto")
    person = models.ForeignKey("finance.Party", models.PROTECT, verbose_name="Persona")
    profile = models.CharField("Perfil contratado", max_length=120)
    dedication = ScaledDecimalField("Dedicación comprometida (%)", places=6)
    start = models.DateField("Desde")
    end = models.DateField("Hasta", null=True, blank=True)
    authorized = models.BooleanField("El cliente lo autorizó", default=False)
    replaces = models.ForeignKey(
        "finance.Party", models.PROTECT, null=True, blank=True, related_name="+", verbose_name="Reemplaza a"
    )

    def __str__(self):
        return f"{self.person} · {self.profile}"


class Policy(OrgModel):
    project = models.ForeignKey(
        Project, models.CASCADE, null=True, blank=True, related_name="policies", verbose_name="Proyecto"
    )
    insurer = models.CharField("Aseguradora", max_length=120)
    number = models.CharField("Número de póliza", max_length=60)
    coverage = models.CharField("Amparo", max_length=200)
    insured_value = MoneyField("Valor asegurado", default=0)
    premium = MoneyField("Prima", default=0)
    start = models.DateField("Vigente desde")
    end = models.DateField("Vigente hasta")
    search_fields = ("number", "insurer", "coverage")

    def __str__(self):
        return f"Póliza {self.number} · {self.coverage}"


class ContractDocument(OrgModel):
    """Client file: what must be delivered, to whom, and the proof that it was."""

    CHANNELS = [
        ("secop", "SECOP II"),
        ("siif", "SIIF Nación"),
        ("portal", "Portal del cliente"),
        ("email", "Correo"),
        ("physical", "Entrega física"),
    ]
    STATES = [
        ("pending", "Pendiente"),
        ("ready", "Listo"),
        ("filed", "Radicado"),
        ("rejected", "Rechazado"),
        ("accepted", "Aceptado"),
    ]
    project = models.ForeignKey(Project, models.CASCADE, related_name="file_documents", verbose_name="Proyecto")
    claim = models.ForeignKey(
        ProgressClaim, models.CASCADE, null=True, blank=True, related_name="documents", verbose_name="Acta"
    )
    name = models.CharField("Documento", max_length=200)
    position = models.PositiveSmallIntegerField("Orden", default=1)
    channel = models.CharField("Canal", max_length=10, choices=CHANNELS, default="email")
    responsible = models.CharField("Responsable", max_length=120, blank=True)
    status = models.CharField("Estado", max_length=10, choices=STATES, default="pending")
    filing_number = models.CharField("Radicado", max_length=120, blank=True)
    filed_at = models.DateField("Fecha de radicación", null=True, blank=True)
    rejection = models.CharField("Motivo del rechazo", max_length=300, blank=True)
    search_fields = ("name", "filing_number", "project__name")

    def __str__(self):
        return self.name


class RevenueRecognition(OrgModel):
    project = models.ForeignKey(Project, models.PROTECT, related_name="recognitions", verbose_name="Proyecto")
    claim = models.ForeignKey(ProgressClaim, models.PROTECT, null=True, blank=True, verbose_name="Acta")
    date = models.DateField("Fecha")
    amount = MoneyField("Ingreso que se reconoce")
    basis = models.CharField("Memoria de cálculo", max_length=500)
    reliable = models.BooleanField("El avance se puede estimar con fiabilidad", default=False)
    billed = MoneyField("Ya facturado", default=0)
    posted = models.BooleanField("Contabilizado", default=False)

    @property
    def open(self):
        return self.amount - self.billed

    def __str__(self):
        return f"Ingreso reconocido · {self.project.code}"


class JointVenture(OrgModel):
    KINDS = [("consorcio", "Consorcio"), ("ut", "Unión temporal")]
    name = models.CharField("Nombre", max_length=200)
    kind = models.CharField("Tipo", max_length=10, choices=KINDS)
    nit = models.CharField("NIT", max_length=20, blank=True)
    project = models.ForeignKey(
        Project, models.PROTECT, null=True, blank=True, related_name="ventures", verbose_name="Proyecto"
    )
    representative = models.CharField("Representante", max_length=120, blank=True)
    invoicing_mode = models.CharField("Quién factura", max_length=200, blank=True)
    bank_account = models.CharField("Cuenta del acuerdo", max_length=120, blank=True)
    status = models.CharField(
        "Estado", max_length=10, choices=[("active", "Vigente"), ("settled", "Liquidado")], default="active"
    )
    search_fields = ("name", "nit")

    def __str__(self):
        return self.name


class VentureMember(OrgModel):
    venture = models.ForeignKey(JointVenture, models.CASCADE, related_name="members", verbose_name="Acuerdo")
    party = models.ForeignKey("finance.Party", models.PROTECT, null=True, blank=True, verbose_name="Integrante")
    is_us = models.BooleanField("Somos nosotros", default=False)
    percent = ScaledDecimalField("Participación (%)", places=6)

    def __str__(self):
        return str(self.party or "Nuestra empresa")


class VentureReport(OrgModel):
    """Figures certified by the venture's administrator for one period, at 100 %."""

    venture = models.ForeignKey(JointVenture, models.CASCADE, related_name="reports", verbose_name="Acuerdo")
    date = models.DateField("Fecha de corte")
    income = MoneyField("Ingresos del acuerdo", default=0)
    costs = MoneyField("Costos y gastos del acuerdo", default=0)
    withholdings = MoneyField("Retenciones a favor", default=0)
    contributions = MoneyField("Nuestros aportes según el administrador", default=0)
    contributions_books = MoneyField("Nuestros aportes según nuestros libros", default=0)
    certified = models.BooleanField("Certificación recibida", default=False)
    posted = models.BooleanField("Contabilizado", default=False)

    def share(self, value) -> Decimal:
        from core.money import money

        us = self.venture.members.filter(is_us=True).first()
        return money(value * us.percent / 100) if us else ZERO

    def __str__(self):
        return f"{self.venture} a {self.date:%d/%m/%Y}"
