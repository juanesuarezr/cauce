from core.models import CostCenter, OrgModel, User
from core.money import MoneyField, ScaledDecimalField
from django.db import models


class Employee(OrgModel):
    CONTRACTS = [
        ("indefinite", "Término indefinido"),
        ("fixed", "Término fijo"),
        ("work", "Obra o labor"),
        ("apprentice", "Aprendizaje"),
    ]
    party = models.OneToOneField("finance.Party", models.PROTECT, verbose_name="Persona")
    contract = models.CharField("Tipo de contrato", max_length=12, choices=CONTRACTS, default="indefinite")
    position = models.CharField("Cargo", max_length=120)
    start = models.DateField("Fecha de ingreso")
    end = models.DateField("Fecha de retiro", null=True, blank=True)
    end_reason = models.CharField("Motivo del retiro", max_length=200, blank=True)
    salary = MoneyField("Salario mensual")
    cost_center = models.ForeignKey(CostCenter, models.PROTECT, null=True, blank=True, verbose_name="Centro de costo")
    risk_class = models.PositiveSmallIntegerField("Clase de riesgo laboral (1 a 5)", default=1)
    health_provider = models.CharField("EPS", max_length=120, blank=True)
    pension_fund = models.CharField("Fondo de pensión", max_length=120, blank=True)
    severance_fund = models.CharField("Fondo de cesantías", max_length=120, blank=True)
    vacation_taken = ScaledDecimalField("Días de vacaciones disfrutados", places=6, default=0)
    search_fields = ("party__name", "party__nit", "position")

    def __str__(self):
        return str(self.party)


class PayrollEvent(OrgModel):
    KINDS = [
        ("overtime", "Horas extra o recargo"),
        ("commission", "Comisión"),
        ("bonus", "Pago no salarial"),
        ("vacation", "Vacaciones"),
        ("sick", "Incapacidad"),
        ("leave", "Licencia remunerada"),
        ("unpaid", "Licencia no remunerada"),
        ("loan", "Descuento de préstamo o libranza"),
        ("garnishment", "Embargo"),
        ("other_deduction", "Otro descuento autorizado"),
    ]
    employee = models.ForeignKey(Employee, models.CASCADE, related_name="events", verbose_name="Persona")
    kind = models.CharField("Novedad", max_length=16, choices=KINDS)
    date = models.DateField("Fecha")
    days = ScaledDecimalField("Días", places=6, default=0)
    amount = MoneyField("Valor", default=0)
    support = models.CharField("Autorización o soporte", max_length=300)
    health_note = models.CharField("Dato médico (reservado)", max_length=300, blank=True)
    recovered = models.BooleanField("Recobro recibido", default=False)
    approved = models.BooleanField("Aprobada", default=False)

    def __str__(self):
        return f"{self.get_kind_display()} · {self.employee}"


class PayrollRun(OrgModel):
    STATES = [
        ("draft", "Reuniendo novedades"),
        ("simulated", "Simulada"),
        ("approved", "Aprobada"),
        ("posted", "Contabilizada"),
    ]
    year = models.PositiveSmallIntegerField("Año")
    month = models.PositiveSmallIntegerField("Mes")
    kind = models.CharField(
        "Tipo",
        max_length=12,
        choices=[("monthly", "Nómina del mes"), ("adjustment", "Ajuste de una nómina anterior")],
        default="monthly",
    )
    adjusts = models.ForeignKey("self", models.PROTECT, null=True, blank=True, verbose_name="Nómina que se ajusta")
    status = models.CharField("Estado", max_length=10, choices=STATES, default="draft")
    prepared_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+")
    approved_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+")
    pila_receipt = models.CharField("Planilla de aportes pagada", max_length=120, blank=True)
    electronic_receipt = models.CharField("Soporte de nómina electrónica", max_length=160, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "year", "month"], condition=models.Q(kind="monthly"), name="one_payroll_per_month"
            )
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.month:02d}/{self.year}"


class Payslip(OrgModel):
    run = models.ForeignKey(PayrollRun, models.CASCADE, related_name="slips", verbose_name="Nómina")
    employee = models.ForeignKey(Employee, models.PROTECT, related_name="slips", verbose_name="Persona")
    # [{"concept","label","kind": earning|deduction|employer|provision,"amount","rule","facts"}]
    lines = models.JSONField(default=list)
    earnings = MoneyField("Devengado", default=0)
    deductions = MoneyField("Descuentos", default=0)
    net = MoneyField("Neto a pagar", default=0)
    employer = MoneyField("Aportes de la empresa", default=0)
    provisions = MoneyField("Prestaciones", default=0)
    delivered = models.BooleanField("Desprendible entregado", default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "employee"], name="one_payslip")]

    @property
    def cost(self):
        return self.earnings + self.employer + self.provisions

    def __str__(self):
        return f"{self.employee} · {self.run}"
