from core.models import OrgModel, User
from core.money import MoneyField
from django.db import models
from django.db.models import Q


class RuleVersion(OrgModel):
    STATES = [
        ("example", "Ejemplo para practicar"),
        ("unverified", "Sin validar"),
        ("verified", "Validada"),
        ("withdrawn", "Retirada"),
    ]
    key = models.CharField("Regla", max_length=80)
    number = models.CharField("Versión", max_length=20)
    title = models.CharField("Título", max_length=200)
    jurisdiction = models.CharField("Jurisdicción", max_length=80, default="Colombia")
    authority = models.CharField("Autoridad", max_length=160, blank=True)
    source_url = models.URLField("Fuente oficial", blank=True)
    section = models.CharField("Artículo o sección", max_length=160, blank=True)
    published_at = models.DateField("Fecha de publicación", null=True, blank=True)
    valid_from = models.DateField("Vigente desde", null=True, blank=True)
    valid_to = models.DateField("Vigente hasta", null=True, blank=True)
    checked_at = models.DateField("Última comprobación", null=True, blank=True)
    status = models.CharField("Estado de revisión", max_length=12, choices=STATES, default="unverified")
    requires = models.JSONField("Datos que exige", default=list)
    applies = models.JSONField("Cuándo aplica", default=dict, blank=True)
    formula = models.JSONField("Cálculo", default=dict)
    rounding = models.CharField(
        "Redondeo",
        max_length=12,
        choices=[("cent", "Centavo"), ("peso", "Peso"), ("thousand", "Mil pesos")],
        default="peso",
    )
    exceptions = models.TextField("Excepciones", blank=True)
    examples = models.JSONField("Casos de prueba", default=list)
    verified_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+", verbose_name="Validó")
    search_fields = ("key", "title", "jurisdiction")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "key", "number"], name="one_rule_version")]

    def __str__(self):
        return f"{self.title} · {self.number}"


class RuleUse(models.Model):
    """Which immutable version produced each figure."""

    rule = models.ForeignKey(RuleVersion, models.PROTECT, related_name="uses")
    fact_date = models.DateField()
    facts = models.JSONField()
    result = MoneyField()
    context = models.CharField(max_length=160)
    at = models.DateTimeField(auto_now_add=True)


class Obligation(OrgModel):
    KINDS = [
        ("rut", "Actualización del RUT"),
        ("local_registry", "Registro tributario local"),
        ("numbering", "Numeración de facturas"),
        ("enabling", "Habilitación del facturador"),
        ("vat", "IVA"),
        ("withholding", "Retenciones"),
        ("simple", "Régimen SIMPLE"),
        ("income", "Renta"),
        ("fiscal_reconciliation", "Conciliación fiscal"),
        ("exogenous", "Información exógena nacional"),
        ("foreign_assets", "Activos en el exterior o precios de transferencia"),
        ("ica", "Industria y comercio (ICA)"),
        ("reteica", "Retención de ICA"),
        ("local_exogenous", "Información exógena municipal"),
        ("property", "Predial, vehículos y otros"),
        ("pila", "Aportes de nómina (PILA)"),
        ("e_payroll", "Nómina electrónica"),
        ("prima", "Prima de servicios"),
        ("severance_interest", "Intereses a las cesantías"),
        ("severance", "Consignación de cesantías"),
        ("certificates", "Certificados de retención"),
        ("mercantile", "Matrícula mercantil"),
        ("rup", "Registro de proponentes (RUP)"),
        ("supervisor", "Informes a supervisores"),
        ("deposit", "Depósito de estados financieros"),
        ("beneficial_owner", "Beneficiarios finales (RUB)"),
        ("environmental", "Registro ambiental"),
        ("compliance_program", "SAGRILAFT o PTEE"),
        ("exchange", "Obligaciones cambiarias"),
        ("request", "Requerimiento de una autoridad"),
        ("safety", "Seguridad y salud en el trabajo"),
        ("other", "Otra"),
    ]
    STATES = [
        ("open", "Pendiente"),
        ("prepared", "Preparada"),
        ("filed", "Presentada"),
        ("not_applicable", "No aplica"),
    ]
    kind = models.CharField("Obligación", max_length=24, choices=KINDS)
    name = models.CharField("Nombre", max_length=200)
    jurisdiction = models.CharField("Municipio o entidad", max_length=120, default="Colombia")
    period = models.CharField("Periodo", max_length=40)
    start = models.DateField("Inicio del periodo", null=True, blank=True)
    end = models.DateField("Fin del periodo", null=True, blank=True)
    official_date = models.DateField("Fecha oficial", null=True, blank=True)
    official_source = models.CharField("Fuente de la fecha oficial", max_length=300, blank=True)
    internal_date = models.DateField("Fecha interna para tenerla lista", null=True, blank=True)
    responsible = models.CharField("Responsable", max_length=120, blank=True)
    status = models.CharField("Estado", max_length=16, choices=STATES, default="open")
    reason = models.CharField("Motivo si no aplica", max_length=300, blank=True)
    receipt = models.CharField("Número de presentación o radicado", max_length=160, blank=True)
    filed_at = models.DateField("Fecha de presentación", null=True, blank=True)
    paid = MoneyField("Valor pagado", null=True, blank=True)
    search_fields = ("name", "jurisdiction", "period", "receipt")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "kind", "jurisdiction", "period", "name"], name="one_obligation")
        ]

    @property
    def date_label(self):
        return (
            f"{self.official_date:%d/%m/%Y}" if self.official_date and self.official_source else "Fecha por confirmar"
        )

    def __str__(self):
        return f"{self.name} · {self.period}"


class Filing(OrgModel):
    """Working paper with a trace per box. It is never presented as a filed return."""

    obligation = models.OneToOneField(Obligation, models.CASCADE, related_name="filing", verbose_name="Obligación")
    lines = models.JSONField(default=list)
    status = models.CharField(
        "Estado",
        max_length=10,
        choices=[("draft", "Borrador para revisión"), ("reviewed", "Revisado")],
        default="draft",
    )
    reviewed_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+")
    note = models.CharField("Nota de la revisión", max_length=500, blank=True)

    def __str__(self):
        return f"Papel de trabajo · {self.obligation}"


class CorporateAct(OrgModel):
    """Shareholder decisions and professional certifications with their accounting effect, when there is one."""

    KINDS = [
        ("minutes", "Acta de asamblea"),
        ("dividends", "Distribución de utilidades"),
        ("reserve", "Reserva"),
        ("capital", "Capitalización"),
        ("certification", "Certificación contable"),
        ("opinion", "Dictamen o informe"),
        ("estimate", "Estimación contable"),
    ]
    kind = models.CharField("Tipo", max_length=14, choices=KINDS)
    date = models.DateField("Fecha")
    title = models.CharField("Asunto", max_length=200)
    amount = MoneyField("Valor", null=True, blank=True)
    basis = models.TextField("Sustento", blank=True)
    responsible = models.CharField("Quién firma o decide", max_length=160)
    posted = models.BooleanField("Contabilizado", default=False)
    search_fields = ("title", "responsible")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount__isnull=True) | Q(amount__gte=0), name="act_amount_positive")
        ]

    def __str__(self):
        return self.title
