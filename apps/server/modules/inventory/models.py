from datetime import date

from core.models import Append, OrgModel, User
from core.money import MoneyField, ScaledDecimalField
from django.db import models
from django.db.models import Q


class Item(OrgModel):
    KINDS = [
        ("reagent", "Reactivo"),
        ("standard", "Patrón"),
        ("container", "Envase"),
        ("consumable", "Consumible"),
        ("ppe", "Protección personal"),
        ("other", "Otro"),
    ]
    code = models.CharField("Código", max_length=40)
    name = models.CharField("Nombre", max_length=160)
    kind = models.CharField("Tipo", max_length=12, choices=KINDS, default="consumable")
    unit = models.CharField("Unidad de uso", max_length=20)
    purchase_unit = models.CharField("Unidad de compra", max_length=20, blank=True)
    factor = ScaledDecimalField("Unidades de uso por unidad de compra", places=6, default=1)
    minimum = ScaledDecimalField("Existencia mínima", places=6, default=0)
    active = models.BooleanField("Activo", default=True)
    search_fields = ("code", "name")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "code"], name="one_item_code")]

    def __str__(self):
        return self.name


class StockLot(OrgModel):
    item = models.ForeignKey(Item, models.PROTECT, related_name="lots", verbose_name="Insumo")
    lot = models.CharField("Lote", max_length=60)
    warehouse = models.CharField("Almacén", max_length=80, default="Principal")
    supplier = models.ForeignKey("finance.Party", models.PROTECT, null=True, blank=True, verbose_name="Proveedor")
    expires = models.DateField("Vence", null=True, blank=True)
    status = models.CharField(
        "Estado", max_length=10, choices=[("ok", "Disponible"), ("review", "En revisión")], default="ok"
    )
    quantity = ScaledDecimalField("Existencia", places=6, default=0)
    value = MoneyField("Valor", default=0)
    reserved = ScaledDecimalField("Reservado", places=6, default=0)
    search_fields = ("item__name", "item__code", "lot")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "item", "lot", "warehouse"], name="one_lot"),
            models.CheckConstraint(condition=Q(quantity__gte=0) & Q(value__gte=0), name="stock_not_negative"),
        ]

    def __str__(self):
        return f"{self.item} · lote {self.lot}"


class StockMove(OrgModel):
    KINDS = [
        ("in", "Entrada"),
        ("out", "Consumo"),
        ("return", "Devolución"),
        ("transfer", "Traslado"),
        ("adjust", "Ajuste por conteo"),
        ("loss", "Baja"),
    ]
    lot = models.ForeignKey(StockLot, models.PROTECT, related_name="moves", verbose_name="Lote")
    kind = models.CharField("Movimiento", max_length=10, choices=KINDS)
    date = models.DateField("Fecha", default=date.today)
    quantity = ScaledDecimalField("Cantidad", places=6)
    value = MoneyField("Valor")
    order = models.ForeignKey("lab.ServiceOrder", models.PROTECT, null=True, blank=True, verbose_name="Orden")
    bill = models.ForeignKey("finance.Bill", models.PROTECT, null=True, blank=True, verbose_name="Factura de compra")
    reason = models.CharField("Motivo", max_length=300, blank=True)
    objects = Append.as_manager()

    def __str__(self):
        return f"{self.get_kind_display()} · {self.lot}"


class StockCount(OrgModel):
    lot = models.ForeignKey(StockLot, models.PROTECT, verbose_name="Lote")
    date = models.DateField("Fecha", default=date.today)
    counted = ScaledDecimalField("Cantidad contada", places=6)
    system = ScaledDecimalField("Cantidad en el sistema", places=6, default=0)
    explanation = models.CharField("Explicación", max_length=300, blank=True)
    status = models.CharField(
        "Estado", max_length=10, choices=[("pending", "Por aprobar"), ("approved", "Aprobado")], default="pending"
    )
    approved_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+")

    @property
    def difference(self):
        return self.counted - self.system

    def __str__(self):
        return f"Conteo {self.lot}"


class Equipment(OrgModel):
    OWN = [("own", "Propio"), ("rented", "Alquilado"), ("loan", "En préstamo")]
    STATES = [("active", "En uso"), ("maintenance", "En mantenimiento"), ("idle", "Sin uso"), ("retired", "Retirado")]
    serial = models.CharField("Serial", max_length=80)
    name = models.CharField("Equipo", max_length=160)
    ownership = models.CharField("Propiedad", max_length=8, choices=OWN, default="own")
    custodian = models.CharField("Responsable", max_length=120, blank=True)
    location = models.CharField("Ubicación", max_length=120, blank=True)
    status = models.CharField("Estado", max_length=12, choices=STATES, default="active")
    cost = MoneyField("Costo", default=0)
    residual = MoneyField("Valor al final de la vida útil", default=0)
    life_months = models.PositiveSmallIntegerField("Vida útil (meses)", default=60)
    available_from = models.DateField("Disponible desde", null=True, blank=True)
    depreciated = MoneyField("Depreciación acumulada", default=0)
    hourly_cost = MoneyField("Costo de uso por hora", default=0)
    bill = models.ForeignKey("finance.Bill", models.PROTECT, null=True, blank=True, verbose_name="Factura de compra")
    search_fields = ("serial", "name", "custodian", "location")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "serial"], name="one_equipment_serial")]

    def __str__(self):
        return f"{self.name} · {self.serial}"


class Maintenance(OrgModel):
    KINDS = [
        ("calibration", "Calibración"),
        ("verification", "Verificación"),
        ("maintenance", "Mantenimiento"),
        ("repair", "Reparación"),
        ("audit", "Auditoría o evaluación"),
        ("aptitude", "Ensayo de aptitud"),
    ]
    equipment = models.ForeignKey(
        Equipment, models.CASCADE, null=True, blank=True, related_name="services", verbose_name="Equipo"
    )
    kind = models.CharField("Servicio", max_length=12, choices=KINDS)
    due_date = models.DateField("Fecha programada")
    budget = MoneyField("Presupuesto", default=0)
    done_at = models.DateField("Fecha realizada", null=True, blank=True)
    certificate = models.CharField("Certificado", max_length=160, blank=True)
    bill = models.ForeignKey("finance.Bill", models.PROTECT, null=True, blank=True, verbose_name="Factura")
    search_fields = ("equipment__name", "certificate")

    def __str__(self):
        return f"{self.get_kind_display()} · {self.equipment or 'laboratorio'}"


class EquipmentUse(OrgModel):
    equipment = models.ForeignKey(Equipment, models.PROTECT, related_name="uses", verbose_name="Equipo")
    order = models.ForeignKey(
        "lab.ServiceOrder", models.PROTECT, null=True, blank=True, verbose_name="Orden (vacío si estuvo ocioso)"
    )
    date = models.DateField("Fecha", default=date.today)
    hours = ScaledDecimalField("Horas", places=6)

    def __str__(self):
        return f"{self.equipment} · {self.hours.normalize():f} h"


class DepreciationRun(OrgModel):
    year = models.PositiveSmallIntegerField("Año")
    month = models.PositiveSmallIntegerField("Mes")
    total = MoneyField("Depreciación del mes", default=0)
    lines = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["org", "year", "month"], name="one_depreciation_per_month")]

    def __str__(self):
        return f"Depreciación {self.month:02d}/{self.year}"


class WasteRecord(OrgModel):
    site = models.ForeignKey("core.Site", models.PROTECT, null=True, blank=True, verbose_name="Sede")
    date = models.DateField("Fecha de retiro", default=date.today)
    description = models.CharField("Residuo", max_length=200)
    quantity_kg = ScaledDecimalField("Cantidad (kg)", places=6)
    manager = models.ForeignKey("finance.Party", models.PROTECT, null=True, blank=True, verbose_name="Gestor")
    manifest = models.CharField("Manifiesto", max_length=80, blank=True)
    certificate = models.CharField("Certificado de disposición", max_length=80, blank=True)
    bill = models.ForeignKey("finance.Bill", models.PROTECT, null=True, blank=True, verbose_name="Factura")

    def __str__(self):
        return f"{self.description} · {self.date:%d/%m/%Y}"
