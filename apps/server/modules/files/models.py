from core.models import Organization, OrgModel, User
from core.money import MoneyField
from django.db import models


class StoredFile(models.Model):
    """Content-addressed private file. Never exposed by path, only through an authorized document."""

    org = models.ForeignKey(Organization, models.CASCADE)
    sha256 = models.CharField(max_length=64)
    name = models.CharField(max_length=200)
    mime = models.CharField(max_length=80)
    size = models.PositiveIntegerField()
    path = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "sha256"], name="one_file_per_content")]

    def __str__(self):
        return self.name


class FileContent(models.Model):
    """Bytes in the database, only for the public trial: it runs without a disk of its own."""

    file = models.OneToOneField(StoredFile, models.CASCADE, primary_key=True)
    content = models.BinaryField()

    def __str__(self):
        return str(self.file)


class Document(OrgModel):
    KINDS = [
        ("bill", "Factura recibida"),
        ("credit_note", "Nota crédito"),
        ("debit_note", "Nota débito"),
        ("invoice", "Factura de venta"),
        ("support", "Soporte"),
    ]
    STATES = [
        ("review", "Por revisar"),
        ("compare", "Posible duplicado"),
        ("conflict", "Datos que no coinciden"),
        ("registered", "Registrado"),
        ("discarded", "Descartado"),
    ]
    kind = models.CharField("Tipo de documento", max_length=20, choices=KINDS, default="bill")
    status = models.CharField("Estado", max_length=20, choices=STATES, default="review")
    issuer_nit = models.CharField("NIT de quien factura", max_length=20, blank=True)
    issuer_name = models.CharField("Nombre de quien factura", max_length=200, blank=True)
    customer_nit = models.CharField("NIT de quien compra", max_length=20, blank=True)
    number = models.CharField("Número", max_length=40, blank=True)
    cufe = models.CharField("Código único (CUFE)", max_length=120, blank=True)
    issue_date = models.DateField("Fecha de la factura", null=True, blank=True)
    due_date = models.DateField("Fecha de vencimiento", null=True, blank=True)
    currency = models.CharField("Moneda", max_length=3, default="COP")
    subtotal = MoneyField("Valor antes de impuestos", null=True, blank=True)
    tax = MoneyField("IVA", null=True, blank=True)
    total = MoneyField("Total", null=True, blank=True)
    description = models.CharField("Concepto", max_length=300, blank=True)
    semantic_key = models.CharField(max_length=200, blank=True)
    possible_duplicate_of = models.ForeignKey("self", models.SET_NULL, null=True, blank=True)
    conflicts = models.JSONField(default=list)
    suggested_project = models.ForeignKey(
        "projects.Project", models.SET_NULL, null=True, blank=True, verbose_name="Proyecto sugerido"
    )
    suggestion_reason = models.CharField(max_length=300, blank=True)
    step = models.CharField(max_length=20, default="data")
    search_fields = ("issuer_nit", "issuer_name", "number", "cufe", "total", "description")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "semantic_key"], condition=~models.Q(semantic_key=""), name="one_document_per_identity"
            )
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.number or 'sin número'} · {self.issuer_name or self.issuer_nit}"


class DocumentFile(models.Model):
    document = models.ForeignKey(Document, models.CASCADE, related_name="files")
    file = models.ForeignKey(StoredFile, models.PROTECT)
    source = models.CharField(max_length=10)  # xml | pdf | image | ocr | ack | other

    class Meta:
        constraints = [models.UniqueConstraint(fields=["document", "file"], name="one_link_per_document_file")]


class Arrival(models.Model):
    document = models.ForeignKey(Document, models.CASCADE, related_name="arrivals")
    file = models.ForeignKey(StoredFile, models.PROTECT)
    channel = models.CharField(max_length=20)
    original_name = models.CharField(max_length=200)
    repeated = models.BooleanField(default=False)
    at = models.DateTimeField(auto_now_add=True)
    by = models.ForeignKey(User, models.SET_NULL, null=True)


class FieldEvidence(models.Model):
    document = models.ForeignKey(Document, models.CASCADE, related_name="evidence")
    field = models.CharField(max_length=30)
    value = models.CharField(max_length=300, blank=True)
    raw = models.CharField(max_length=300, blank=True)
    transformation = models.CharField(max_length=120, blank=True)
    file = models.ForeignKey(StoredFile, models.PROTECT, null=True)
    source = models.CharField(max_length=10)
    locator = models.CharField(max_length=200, blank=True)
    confidence = models.CharField(max_length=10)  # structured | high | low | person
    author = models.CharField(max_length=80, blank=True)
    at = models.DateTimeField(auto_now_add=True)


class AttachmentLink(models.Model):
    """Evidence attached to any record: conformity, receipt, signed deed, certificate."""

    org = models.ForeignKey(Organization, models.CASCADE)
    file = models.ForeignKey(StoredFile, models.PROTECT)
    model = models.CharField(max_length=60)
    object_id = models.UUIDField()
    purpose = models.CharField(max_length=60)
    note = models.CharField(max_length=300, blank=True)
    by = models.ForeignKey(User, models.SET_NULL, null=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["org", "model", "object_id"])]


class ImportBatch(OrgModel):
    STATES = [
        ("needs_format", "Falta elegir el formato"),
        ("preview", "Lista para revisar"),
        ("committed", "Importada"),
        ("reverted", "Revertida"),
    ]
    kind = models.CharField("Qué se importa", max_length=30)
    file = models.ForeignKey(StoredFile, models.PROTECT)
    options = models.JSONField(default=dict)
    needs = models.JSONField(default=list)
    status = models.CharField("Estado", max_length=20, choices=STATES, default="preview")
    summary = models.JSONField(default=dict)

    def __str__(self):
        return f"Importación de {self.file.name}"


class ImportRow(models.Model):
    batch = models.ForeignKey(ImportBatch, models.CASCADE, related_name="rows")
    number = models.PositiveIntegerField()
    raw = models.JSONField()
    data = models.JSONField(default=dict)
    state = models.CharField(max_length=12)  # valid | duplicate | error | imported
    message = models.CharField(max_length=300, blank=True)
    model = models.CharField(max_length=60, blank=True)
    object_id = models.UUIDField(null=True)

    class Meta:
        ordering = ["number"]
