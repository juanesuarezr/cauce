from datetime import date

from core.models import CostCenter, OrgModel, User
from core.money import ZERO, MoneyField, ScaledDecimalField
from django.db import models
from django.db.models import Q, Sum

YES_NO = [("yes", "Sí"), ("no", "No"), ("unknown", "Todavía no sé")]


class Party(OrgModel):
    name = models.CharField("Nombre o razón social", max_length=200)
    nit = models.CharField("NIT o cédula (sin dígito de verificación)", max_length=20)
    is_customer = models.BooleanField("Es cliente", default=False)
    is_supplier = models.BooleanField("Es proveedor", default=False)
    is_employee = models.BooleanField("Es empleado", default=False)
    municipality = models.CharField("Municipio", max_length=80, blank=True)
    email = models.EmailField("Correo", blank=True)
    phone = models.CharField("Teléfono", max_length=40, blank=True)
    must_invoice = models.CharField("Está obligado a facturar", max_length=10, choices=YES_NO, default="unknown")
    must_invoice_reason = models.CharField("Soporte de esa respuesta", max_length=300, blank=True)
    withholding_agent = models.CharField("Es agente retenedor", max_length=10, choices=YES_NO, default="unknown")
    activity = models.CharField("Actividad económica (CIIU)", max_length=60, blank=True)
    portal = models.CharField("Portal o canal donde recibe facturas", max_length=200, blank=True)
    is_public = models.BooleanField("Es entidad pública", default=False)
    foreign = models.BooleanField("Está en el exterior", default=False)
    active = models.BooleanField("Activo", default=True)
    search_fields = ("name", "nit", "email", "municipality")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "nit"], name="one_party_per_nit")]

    def __str__(self):
        return self.name


class BankAccountVersion(OrgModel):
    """Where we pay a third party. A change is a new version that someone else must verify."""

    party = models.ForeignKey(Party, models.CASCADE, related_name="bank_accounts", verbose_name="Beneficiario")
    bank = models.CharField("Banco", max_length=80)
    kind = models.CharField(
        "Tipo de cuenta", max_length=10, choices=[("savings", "Ahorros"), ("checking", "Corriente")], default="savings"
    )
    account_number = models.CharField("Número de cuenta", max_length=40)
    holder_id = models.CharField("Identificación del titular", max_length=20)
    status = models.CharField(
        "Estado",
        max_length=10,
        choices=[("pending", "Por verificar"), ("verified", "Verificada"), ("replaced", "Reemplazada")],
        default="pending",
    )
    verified_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+", verbose_name="Verificó")
    verification = models.CharField("Cómo se confirmó", max_length=300, blank=True)

    @property
    def masked(self):
        return "•••• " + self.account_number[-4:]

    def __str__(self):
        return f"{self.bank} {self.masked}"


class BankAccount(OrgModel):
    name = models.CharField("Nombre para reconocerla", max_length=80)
    bank = models.CharField("Banco", max_length=80)
    account_number = models.CharField("Número de cuenta", max_length=40)
    kind = models.CharField(
        "Tipo",
        max_length=12,
        choices=[("bank", "Cuenta bancaria"), ("card", "Tarjeta empresarial"), ("restricted", "Fondos restringidos")],
        default="bank",
    )
    project = models.ForeignKey(
        "projects.Project", models.PROTECT, null=True, blank=True, verbose_name="Proyecto (si es cuenta separada)"
    )
    ledger_account = models.OneToOneField("ledger.Account", models.PROTECT, null=True, editable=False)
    active = models.BooleanField("Activa", default=True)
    search_fields = ("name", "bank")

    @property
    def masked(self):
        return "•••• " + self.account_number[-4:]

    def __str__(self):
        return self.name


class Invoice(OrgModel):
    PREP = [("draft", "Borrador"), ("ready", "Lista para emitir"), ("issued", "Emitida"), ("void", "Anulada")]
    FISCAL = [
        ("none", "Sin transmitir"),
        ("sent", "Enviada"),
        ("unknown", "Sin respuesta todavía"),
        ("validated", "Validada"),
        ("rejected", "Rechazada por la DIAN"),
        ("practice", "Práctica, sin validez fiscal"),
        ("external", "Emitida en otra herramienta"),
        ("contingency", "En contingencia"),
    ]
    FILING = [
        ("none", "Sin radicar"),
        ("filed", "Radicada"),
        ("returned", "Devuelta por el cliente"),
        ("accepted", "Aceptada"),
    ]
    party = models.ForeignKey(Party, models.PROTECT, verbose_name="Cliente")
    project = models.ForeignKey("projects.Project", models.PROTECT, null=True, blank=True, verbose_name="Proyecto")
    claim = models.OneToOneField("projects.ProgressClaim", models.PROTECT, null=True, blank=True, verbose_name="Acta")
    order = models.ForeignKey(
        "lab.ServiceOrder", models.PROTECT, null=True, blank=True, verbose_name="Orden de servicio"
    )
    number = models.CharField("Número", max_length=40, blank=True)
    date = models.DateField("Fecha de la factura", default=date.today)
    due_date = models.DateField("Fecha de vencimiento", null=True, blank=True)
    currency = models.CharField("Moneda", max_length=3, default="COP")
    subtotal = MoneyField("Valor antes de impuestos", default=0)
    vat = MoneyField("IVA", default=0)
    total = MoneyField("Total", default=0)
    vat_basis = models.CharField("Sustento del IVA", max_length=300, blank=True)
    operation_date = models.DateField("Fecha del servicio terminado", null=True, blank=True)
    municipality = models.CharField("Municipio donde se prestó el servicio", max_length=80, blank=True)
    payment_method = models.CharField(
        "Forma de pago", max_length=10, choices=[("cash", "Contado"), ("credit", "Crédito")], default="credit"
    )
    prep_status = models.CharField("Preparación", max_length=12, choices=PREP, default="draft")
    fiscal_status = models.CharField("Transmisión fiscal", max_length=12, choices=FISCAL, default="none")
    cufe = models.CharField("CUFE", max_length=120, blank=True)
    delivered_at = models.DateField("Fecha de entrega al cliente", null=True, blank=True)
    filing_status = models.CharField("Radicación", max_length=12, choices=FILING, default="none")
    filing_number = models.CharField("Radicado", max_length=80, blank=True)
    filed_at = models.DateField("Fecha de radicación", null=True, blank=True)
    posted = models.BooleanField("Contabilizada", default=False)
    settled = MoneyField("Valor aplicado", default=0)
    dispute = models.CharField("Disputa abierta", max_length=300, blank=True)
    promise_date = models.DateField("Compromiso de pago", null=True, blank=True)
    next_action = models.CharField("Próxima gestión", max_length=300, blank=True)
    search_fields = ("number", "party__name", "party__nit", "cufe", "total", "filing_number")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "number"], condition=~Q(number=""), name="one_invoice_number"),
            models.CheckConstraint(condition=Q(settled__lte=models.F("total")), name="invoice_not_overapplied"),
        ]
        indexes = [models.Index(fields=["org", "date"])]

    def __str__(self):
        return f"Factura {self.number or 'en borrador'} · {self.party}"

    @property
    def balance(self):
        return self.total - self.settled if self.posted else ZERO

    @property
    def planned_deductions(self):
        return self.deductions.filter(applied=False).aggregate(s=Sum("amount"))["s"] or ZERO

    @property
    def expected_cash(self):
        """What should still reach the bank: balance minus supported deductions not yet applied."""
        return self.balance - self.planned_deductions


class InvoiceLine(models.Model):
    invoice = models.ForeignKey(Invoice, models.CASCADE, related_name="lines")
    description = models.CharField(max_length=300)
    quantity = ScaledDecimalField(places=6, default=1)
    unit_price = MoneyField()
    amount = MoneyField()
    vat_rate = ScaledDecimalField(places=6, default=0)
    vat = MoneyField(default=0)


class Deduction(OrgModel):
    """Supported difference between an invoice and the cash that will arrive."""

    KINDS = [
        ("advance", "Anticipo aplicado"),
        ("income_withholding", "Retención de renta"),
        ("vat_withholding", "Retención de IVA"),
        ("municipal_withholding", "Retención de ICA"),
        ("contract_guarantee", "Garantía retenida"),
        ("stamp", "Estampilla o descuento territorial"),
        ("other", "Otro descuento sustentado"),
    ]
    invoice = models.ForeignKey(Invoice, models.CASCADE, related_name="deductions", verbose_name="Factura")
    kind = models.CharField("Tipo de descuento", max_length=24, choices=KINDS)
    amount = MoneyField("Valor")
    base = MoneyField("Base", null=True, blank=True)
    support = models.CharField("Soporte (cláusula, certificado o acta)", max_length=300)
    municipality = models.CharField("Municipio", max_length=80, blank=True)
    advance = models.ForeignKey("Advance", models.PROTECT, null=True, blank=True, verbose_name="Anticipo")
    applied = models.BooleanField("Aplicado", default=False)
    release_date = models.DateField("Fecha posible de devolución", null=True, blank=True)
    release_condition = models.CharField("Condición de devolución", max_length=300, blank=True)
    released = MoneyField("Valor devuelto", default=0)
    certificate = models.BooleanField("Certificado recibido", default=False)
    search_fields = ("support", "amount")

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="deduction_positive")]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.support}"


class FiscalEvent(OrgModel):
    KINDS = [
        ("prepared", "Preparada"),
        ("sent", "Enviada"),
        ("validated", "Validada"),
        ("rejected", "Rechazada"),
        ("unknown", "Sin respuesta"),
        ("delivered", "Entregada"),
        ("filed", "Radicada"),
        ("returned", "Devuelta"),
        ("accepted", "Aceptada"),
        ("receipt_ack", "Acuse de recibo de la factura"),
        ("goods_ack", "Recibo del bien o servicio"),
        ("claim", "Reclamo"),
        ("contingency", "Contingencia"),
        ("assignment", "Cesión"),
        ("reminder", "Recordatorio preparado"),
        ("contact", "Gestión de cobro"),
    ]
    invoice = models.ForeignKey(
        Invoice, models.CASCADE, null=True, blank=True, related_name="events", verbose_name="Factura"
    )
    bill = models.ForeignKey("Bill", models.CASCADE, null=True, blank=True, related_name="events", verbose_name="Gasto")
    kind = models.CharField("Evento", max_length=20, choices=KINDS)
    date = models.DateField("Fecha", default=date.today)
    reference = models.CharField("Número o referencia", max_length=160, blank=True)
    note = models.CharField("Detalle", max_length=500, blank=True)

    def __str__(self):
        return self.get_kind_display()


class Note(OrgModel):
    """Credit or debit note. The original document never changes."""

    invoice = models.ForeignKey(
        Invoice, models.PROTECT, null=True, blank=True, related_name="notes", verbose_name="Factura"
    )
    bill = models.ForeignKey("Bill", models.PROTECT, null=True, blank=True, related_name="notes", verbose_name="Gasto")
    number = models.CharField("Número de la nota", max_length=40)
    date = models.DateField("Fecha", default=date.today)
    subtotal = MoneyField("Valor antes de impuestos")
    vat = MoneyField("IVA", default=0)
    reason = models.CharField("Motivo", max_length=300)
    posted = models.BooleanField("Contabilizada", default=False)
    search_fields = ("number", "reason")

    @property
    def total(self):
        return self.subtotal + self.vat

    def __str__(self):
        return f"Nota {self.number}"


class Bill(OrgModel):
    STATES = [
        ("draft", "Borrador"),
        ("review", "Lista para revisar"),
        ("posted", "Contabilizada"),
        ("returned", "Devuelta para corregir"),
        ("reversed", "Reversada"),
    ]
    SUPPORT = [
        ("invoice", "Factura electrónica"),
        ("support_document", "Documento soporte"),
        ("other", "Otro soporte justificado"),
        ("foreign", "Factura del exterior"),
    ]
    supplier = models.ForeignKey(Party, models.PROTECT, verbose_name="Proveedor")
    document = models.OneToOneField("files.Document", models.PROTECT, null=True, blank=True, verbose_name="Documento")
    support_type = models.CharField("Tipo de soporte", max_length=20, choices=SUPPORT, default="invoice")
    support_reason = models.CharField("Por qué se usa ese soporte", max_length=300, blank=True)
    number = models.CharField("Número", max_length=40)
    date = models.DateField("Fecha de la factura", default=date.today)
    due_date = models.DateField("Fecha de vencimiento", null=True, blank=True)
    currency = models.CharField("Moneda", max_length=3, default="COP")
    description = models.CharField("Concepto", max_length=300, blank=True)
    subtotal = MoneyField("Valor antes de impuestos")
    vat = MoneyField("IVA", default=0)
    vat_deductible = models.BooleanField("El IVA se puede descontar", default=False)
    withholding = MoneyField("Retenciones que practicamos", default=0)
    withholding_support = models.CharField("Sustento de las retenciones", max_length=300, blank=True)
    total = MoneyField("Total de la factura")
    project = models.ForeignKey("projects.Project", models.PROTECT, null=True, blank=True, verbose_name="Proyecto")
    order = models.ForeignKey(
        "lab.ServiceOrder", models.PROTECT, null=True, blank=True, verbose_name="Orden de laboratorio"
    )
    cost_center = models.ForeignKey(CostCenter, models.PROTECT, null=True, blank=True, verbose_name="Centro de costo")
    account = models.ForeignKey("ledger.Account", models.PROTECT, null=True, blank=True, verbose_name="Cuenta contable")
    purchase_order = models.ForeignKey(
        "PurchaseOrder", models.PROTECT, null=True, blank=True, verbose_name="Orden de compra"
    )
    no_order_reason = models.CharField("Motivo si no hubo orden previa", max_length=300, blank=True)
    accrual = models.OneToOneField(
        "ledger.Accrual", models.PROTECT, null=True, blank=True, verbose_name="Costo ya estimado"
    )
    status = models.CharField("Estado", max_length=12, choices=STATES, default="draft")
    submitted_by = models.ForeignKey(
        User, models.SET_NULL, null=True, related_name="+", verbose_name="Envió a revisión"
    )
    reviewed_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+", verbose_name="Revisó")
    review_note = models.CharField("Nota de la revisión", max_length=300, blank=True)
    settled = MoneyField("Valor pagado", default=0)
    dispute = models.CharField("Observación al proveedor", max_length=300, blank=True)
    search_fields = ("number", "supplier__name", "supplier__nit", "total", "description")

    class Meta:
        constraints = [
            # A reversed bill frees its number so the correction can be registered.
            models.UniqueConstraint(
                fields=["org", "supplier", "number"],
                condition=~Q(status="reversed"),
                name="one_bill_per_supplier_number",
            ),
            models.CheckConstraint(
                condition=Q(settled__lte=models.F("total") - models.F("withholding")), name="bill_not_overpaid"
            ),
        ]
        indexes = [models.Index(fields=["org", "date"])]

    def __str__(self):
        return f"Factura {self.number} · {self.supplier}"

    @property
    def balance(self):
        return self.total - self.withholding - self.settled if self.status == "posted" else ZERO


class PurchaseOrder(OrgModel):
    number = models.CharField("Número", max_length=30)
    supplier = models.ForeignKey(Party, models.PROTECT, verbose_name="Proveedor")
    project = models.ForeignKey("projects.Project", models.PROTECT, null=True, blank=True, verbose_name="Proyecto")
    order = models.ForeignKey(
        "lab.ServiceOrder", models.PROTECT, null=True, blank=True, verbose_name="Orden de laboratorio"
    )
    description = models.CharField("Qué se compra", max_length=300)
    amount = MoneyField("Valor antes de impuestos")
    expected_date = models.DateField("Fecha esperada", null=True, blank=True)
    status = models.CharField(
        "Estado",
        max_length=12,
        choices=[("open", "Abierta"), ("received", "Recibida"), ("closed", "Cerrada")],
        default="open",
    )
    search_fields = ("number", "supplier__name", "description", "amount")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "number"], name="one_purchase_order")]

    def __str__(self):
        return f"{self.number} · {self.supplier}"


class Advance(OrgModel):
    NATURES = [
        ("advance", "Anticipo para ejecutar el contrato"),
        ("prepayment", "Pago anticipado del precio"),
        ("deposit", "Depósito o garantía"),
        ("supplier", "Anticipo entregado a proveedor"),
        ("employee", "Avance entregado a una persona"),
    ]
    party = models.ForeignKey(Party, models.PROTECT, verbose_name="Tercero")
    project = models.ForeignKey("projects.Project", models.PROTECT, null=True, blank=True, verbose_name="Proyecto")
    nature = models.CharField("Qué clase de recurso es", max_length=12, choices=NATURES)
    basis = models.CharField("Cláusula o soporte de esa clasificación", max_length=300)
    date = models.DateField("Fecha", default=date.today)
    amount = MoneyField("Valor")
    applied = MoneyField("Valor aplicado", default=0)
    bank_account = models.ForeignKey(BankAccount, models.PROTECT, verbose_name="Cuenta bancaria")
    legalize_by = models.DateField("Fecha para legalizar", null=True, blank=True)
    posted = models.BooleanField("Contabilizado", default=False)
    search_fields = ("party__name", "basis", "amount")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(applied__lte=models.F("amount")), name="advance_not_overapplied")
        ]

    @property
    def received(self):
        return self.nature in ("advance", "prepayment", "deposit")

    @property
    def balance(self):
        return self.amount - self.applied

    def __str__(self):
        return f"{self.get_nature_display()} · {self.party}"


class Statement(OrgModel):
    bank_account = models.ForeignKey(BankAccount, models.PROTECT, verbose_name="Cuenta")
    batch = models.OneToOneField("files.ImportBatch", models.PROTECT, null=True)
    start = models.DateField("Desde")
    end = models.DateField("Hasta")
    opening = MoneyField("Saldo inicial", null=True, blank=True)
    closing = MoneyField("Saldo final", null=True, blank=True)

    def __str__(self):
        return f"Extracto {self.bank_account} {self.start:%d/%m/%Y} a {self.end:%d/%m/%Y}"


class BankLine(OrgModel):
    STATES = [("open", "Por aclarar"), ("partial", "Aclarado en parte"), ("matched", "Conciliado")]
    bank_account = models.ForeignKey(BankAccount, models.PROTECT, verbose_name="Cuenta")
    statement = models.ForeignKey(Statement, models.PROTECT, related_name="lines", verbose_name="Extracto")
    date = models.DateField("Fecha")
    description = models.CharField("Descripción del banco", max_length=300)
    reference = models.CharField("Referencia", max_length=120, blank=True)
    bank_id = models.CharField(max_length=120, blank=True)
    fingerprint = models.CharField(max_length=64)
    amount = MoneyField("Valor")
    applied = MoneyField("Valor aclarado", default=0)
    status = models.CharField("Estado", max_length=10, choices=STATES, default="open")
    classification = models.CharField("Clasificación", max_length=30, blank=True)
    search_fields = ("description", "reference", "amount")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bank_account", "bank_id"], condition=~Q(bank_id=""), name="one_line_per_bank_id"
            )
        ]
        indexes = [models.Index(fields=["org", "status", "date"])]

    @property
    def remaining(self):
        return abs(self.amount) - self.applied

    def __str__(self):
        return f"{self.date:%d/%m/%Y} · {self.description}"


class Settlement(OrgModel):
    """One application of money and supported deductions to invoices or bills."""

    number = models.CharField("Recibo", max_length=20)
    date = models.DateField("Fecha")
    direction = models.CharField("Sentido", max_length=3, choices=[("in", "Recaudo"), ("out", "Pago")])
    status = models.CharField(
        "Estado", max_length=10, choices=[("confirmed", "Confirmado"), ("reversed", "Deshecho")], default="confirmed"
    )
    party = models.ForeignKey(Party, models.PROTECT, verbose_name="Tercero")
    reason = models.CharField(max_length=300, blank=True)
    search_fields = ("number", "party__name")

    def __str__(self):
        return f"{self.get_direction_display()} {self.number} · {self.party}"


class SettlementLine(models.Model):
    settlement = models.ForeignKey(Settlement, models.CASCADE, related_name="lines")
    kind = models.CharField(max_length=24)  # cash or a Deduction kind
    amount = MoneyField()
    invoice = models.ForeignKey(Invoice, models.PROTECT, null=True, related_name="settlement_lines")
    bill = models.ForeignKey(Bill, models.PROTECT, null=True, related_name="settlement_lines")
    bank_line = models.ForeignKey(BankLine, models.PROTECT, null=True, related_name="settlement_lines")
    deduction = models.ForeignKey(Deduction, models.PROTECT, null=True)
    advance = models.ForeignKey(Advance, models.PROTECT, null=True, related_name="settlement_lines")
    bank_account = models.ForeignKey(BankAccount, models.PROTECT, null=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="settlement_line_positive")]


class PaymentIntent(OrgModel):
    STATES = [
        ("prepared", "Preparado"),
        ("approved", "Aprobado"),
        ("sent", "Enviado"),
        ("unknown", "Resultado desconocido"),
        ("confirmed", "Confirmado"),
        ("returned", "Devuelto"),
        ("reconciled", "Conciliado"),
        ("cancelled", "Cancelado"),
    ]
    number = models.CharField("Número", max_length=20)
    party = models.ForeignKey(Party, models.PROTECT, verbose_name="Beneficiario")
    beneficiary = models.ForeignKey(BankAccountVersion, models.PROTECT, verbose_name="Cuenta del beneficiario")
    bank_account = models.ForeignKey(BankAccount, models.PROTECT, verbose_name="Banco de origen")
    amount = MoneyField("Valor")
    currency = models.CharField("Moneda", max_length=3, default="COP")
    concept = models.CharField("Concepto", max_length=200)
    due_date = models.DateField("Fecha prevista", null=True, blank=True)
    status = models.CharField("Estado", max_length=12, choices=STATES, default="prepared")
    prepared_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+", verbose_name="Preparó")
    source_model = models.CharField(max_length=60, blank=True)
    source_id = models.UUIDField(null=True)
    receipt = models.CharField("Comprobante", max_length=160, blank=True)
    executed_at = models.DateField("Fecha del pago", null=True, blank=True)
    search_fields = ("number", "party__name", "concept", "amount")

    def __str__(self):
        return f"Pago {self.number} · {self.party}"


class PaymentLine(models.Model):
    intent = models.ForeignKey(PaymentIntent, models.CASCADE, related_name="lines")
    bill = models.ForeignKey(Bill, models.PROTECT, related_name="payment_lines")
    amount = MoneyField()


class Approval(models.Model):
    intent = models.ForeignKey(PaymentIntent, models.CASCADE, related_name="approvals")
    user = models.ForeignKey(User, models.PROTECT)
    digest = models.CharField(max_length=64)
    at = models.DateTimeField(auto_now_add=True)
    valid = models.BooleanField(default=True)


class ExternalAttempt(OrgModel):
    """Identity of an outside call, saved before the call is made."""

    provider = models.CharField("Proveedor", max_length=40)
    operation = models.CharField("Operación", max_length=40)
    external_key = models.CharField("Identidad enviada", max_length=80, unique=True)
    model = models.CharField(max_length=60)
    object_id = models.UUIDField()
    status = models.CharField(
        "Estado",
        max_length=12,
        choices=[
            ("started", "Iniciado"),
            ("unknown", "Sin respuesta"),
            ("confirmed", "Confirmado"),
            ("rejected", "Rechazado"),
        ],
        default="started",
    )
    response = models.JSONField(default=dict)

    def __str__(self):
        return f"{self.operation} · {self.external_key}"


class Expense(OrgModel):
    KINDS = [
        ("petty", "Caja menor"),
        ("travel", "Viaje o viático"),
        ("card", "Tarjeta empresarial"),
        ("personal", "Lo pagó una persona"),
    ]
    STATES = [("draft", "Borrador"), ("review", "Por aprobar"), ("approved", "Aprobado"), ("rejected", "Rechazado")]
    kind = models.CharField("Cómo se pagó", max_length=10, choices=KINDS)
    person = models.ForeignKey(Party, models.PROTECT, verbose_name="Persona")
    date = models.DateField("Fecha", default=date.today)
    amount = MoneyField("Valor")
    description = models.CharField("En qué se gastó", max_length=300)
    project = models.ForeignKey("projects.Project", models.PROTECT, null=True, blank=True, verbose_name="Proyecto")
    order = models.ForeignKey(
        "lab.ServiceOrder", models.PROTECT, null=True, blank=True, verbose_name="Orden de laboratorio"
    )
    cost_center = models.ForeignKey(CostCenter, models.PROTECT, null=True, blank=True, verbose_name="Centro de costo")
    advance = models.ForeignKey(Advance, models.PROTECT, null=True, blank=True, verbose_name="Avance que se legaliza")
    bank_account = models.ForeignKey(BankAccount, models.PROTECT, null=True, blank=True, verbose_name="Tarjeta usada")
    is_personal = models.BooleanField("Es un gasto personal por recuperar", default=False)
    reimbursable = models.BooleanField("El cliente lo reembolsa", default=False)
    status = models.CharField("Estado", max_length=10, choices=STATES, default="draft")
    submitted_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+")
    search_fields = ("description", "person__name", "amount")

    def __str__(self):
        return f"{self.get_kind_display()} · {self.description}"


class CashCount(OrgModel):
    date = models.DateField("Fecha", default=date.today)
    counted = MoneyField("Dinero contado")
    receipts = MoneyField("Recibos sin legalizar", default=0)
    expected = MoneyField("Saldo según los libros", default=0)
    explanation = models.CharField("Explicación de la diferencia", max_length=300, blank=True)

    @property
    def difference(self):
        return self.counted + self.receipts - self.expected

    def __str__(self):
        return f"Arqueo del {self.date:%d/%m/%Y}"


class Loan(OrgModel):
    lender = models.ForeignKey(Party, models.PROTECT, verbose_name="Entidad")
    kind = models.CharField(
        "Tipo",
        max_length=10,
        choices=[("loan", "Préstamo"), ("leasing", "Leasing"), ("rent", "Arrendamiento")],
        default="loan",
    )
    reference = models.CharField("Número del crédito o contrato", max_length=60)
    principal = MoneyField("Capital inicial")
    date = models.DateField("Fecha de inicio")
    paid_principal = MoneyField("Capital pagado", default=0)
    search_fields = ("reference", "lender__name")

    def __str__(self):
        return f"{self.get_kind_display()} {self.reference}"


class LoanInstallment(OrgModel):
    loan = models.ForeignKey(Loan, models.CASCADE, related_name="installments", verbose_name="Préstamo")
    due_date = models.DateField("Fecha de la cuota")
    principal = MoneyField("Capital")
    interest = MoneyField("Intereses", default=0)
    insurance = MoneyField("Seguros", default=0)
    other = MoneyField("Otros cargos", default=0)
    bank_line = models.OneToOneField(
        BankLine, models.PROTECT, null=True, blank=True, verbose_name="Movimiento bancario"
    )
    paid = models.BooleanField("Pagada", default=False)

    @property
    def total(self):
        return self.principal + self.interest + self.insurance + self.other

    def __str__(self):
        return f"Cuota del {self.due_date:%d/%m/%Y} · {self.loan}"


class FxRate(OrgModel):
    currency = models.CharField("Moneda", max_length=3)
    date = models.DateField("Fecha")
    rate = ScaledDecimalField("Pesos por unidad", places=6)
    source = models.CharField("Fuente", max_length=200)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "currency", "date"], name="one_rate_per_day")]

    def __str__(self):
        return f"{self.currency} {self.date:%d/%m/%Y}"
