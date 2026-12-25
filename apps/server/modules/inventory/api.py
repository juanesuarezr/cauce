from datetime import date

from core.api import ExactDecimal, Money, Reason, Resource, command, ref, register
from core.errors import DomainError
from rest_framework import serializers

from modules.finance.models import Bill, Party
from modules.lab.models import ServiceOrder

from . import services
from .models import (
    DepreciationRun,
    Equipment,
    EquipmentUse,
    Item,
    Maintenance,
    StockCount,
    StockLot,
    StockMove,
    WasteRecord,
)

register(
    Resource(
        "items",
        Item,
        "Insumos",
        "insumo",
        read="stock.read",
        write="stock.write",
        order="name",
        fields="code name kind unit purchase_unit factor minimum active",
        filters="kind active",
    )
)
register(
    Resource(
        "lots",
        StockLot,
        "Existencias por lote",
        "lote",
        read="stock.read",
        order="expires",
        fields="item lot warehouse supplier expires status quantity value reserved",
        filters="item warehouse status",
    )
)
register(
    Resource(
        "stock-moves",
        StockMove,
        "Movimientos de inventario",
        "movimiento de inventario",
        read="stock.read",
        order="-created_at",
        fields="lot kind date quantity value order bill reason",
        filters="lot kind order",
    )
)


def _count(c):
    if c._state.adding:
        c.system = StockLot.objects.get(pk=c.lot_id).quantity


register(
    Resource(
        "stock-counts",
        StockCount,
        "Conteos físicos",
        "conteo",
        read="stock.read",
        write="stock.write",
        before_save=_count,
        fields="lot date counted system explanation status",
        editable_fields="lot date counted explanation",
        can_edit=lambda c: False,
        filters="status lot",
        extra={"difference": lambda c: format(c.difference.normalize(), "f")},
    )
)


def _equipment(e):
    if e.residual > e.cost or e.life_months < 1:
        raise DomainError("bad_life", "Revisa el costo, el valor final y la vida útil.")


register(
    Resource(
        "equipment",
        Equipment,
        "Equipos",
        "equipo",
        read="equipment.read",
        write="equipment.write",
        order="name",
        before_save=_equipment,
        fields="serial name ownership custodian location status cost residual life_months available_from depreciated hourly_cost bill",
        editable_fields="serial name ownership custodian location status cost residual life_months available_from hourly_cost bill",
        list_fields="serial name location custodian status",
        filters="status ownership",
    )
)
register(
    Resource(
        "maintenance",
        Maintenance,
        "Calibraciones y mantenimientos",
        "servicio de equipo",
        read="equipment.read",
        write="equipment.write",
        order="due_date",
        fields="equipment kind due_date budget done_at certificate bill",
        filters="equipment kind",
    )
)
register(
    Resource(
        "equipment-uses",
        EquipmentUse,
        "Uso de equipos",
        "uso de equipo",
        read="equipment.read",
        write="lab.write",
        can_edit=lambda u: False,
        fields="equipment order date hours",
        filters="equipment order",
        after_save=lambda u, created: services.use_equipment(u),
    )
)
register(
    Resource(
        "depreciations",
        DepreciationRun,
        "Depreciaciones",
        "depreciación",
        read="ledger.read",
        fields="year month total lines",
        section="books",
    )
)
register(
    Resource(
        "waste",
        WasteRecord,
        "Residuos entregados",
        "retiro de residuos",
        read="stock.read",
        write="stock.write",
        order="-date",
        fields="site date description quantity_kg manager manifest certificate bill",
        filters="site",
    )
)


class QuantityIn(serializers.Serializer):
    quantity = ExactDecimal(max_digits=18, decimal_places=6)
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class InIn(serializers.Serializer):
    item = ref(Item)
    lot = serializers.CharField(max_length=60)
    quantity = ExactDecimal(max_digits=18, decimal_places=6)
    unit_cost = Money()
    warehouse = serializers.CharField(max_length=80, default="Principal")
    in_purchase_unit = serializers.BooleanField(default=False)
    supplier = ref(Party, False)
    expires = serializers.DateField(required=False, allow_null=True)
    bill = ref(Bill, False)


@command("stock/in", cap="stock.write", body=InIn, summary="Registrar una entrada")
def stock_in(ctx, _, data):
    return services.stock_in(ctx.org, **data)


class OutIn(QuantityIn):
    order = ref(ServiceOrder, False)
    date = serializers.DateField(required=False)


@command("lots/<uuid:pk>/consume", cap="stock.write", body=OutIn, on="lots", summary="Registrar un consumo")
def consume(ctx, lot, data):
    services.consume(
        lot, data["quantity"], order=data.get("order"), day=data.get("date"), reason=data.get("reason", "")
    )
    return lot


@command("lots/<uuid:pk>/reserve", cap="stock.write", body=QuantityIn, on="lots", summary="Reservar sin consumir")
def reserve(ctx, lot, data):
    return services.reserve(lot, data["quantity"])


class LossIn(Reason):
    quantity = ExactDecimal(max_digits=18, decimal_places=6)


@command("lots/<uuid:pk>/write-off", cap="stock.write", body=LossIn, on="lots", summary="Dar de baja con motivo")
def write_off(ctx, lot, data):
    services.write_off(lot, data["quantity"], data["reason"])
    return lot


class StockMoveIn(QuantityIn):
    warehouse = serializers.CharField(max_length=80)


@command("lots/<uuid:pk>/move", cap="stock.write", body=StockMoveIn, on="lots", summary="Trasladar a otro almacén")
def move(ctx, lot, data):
    return services.move_lot(lot, data["quantity"], data["warehouse"], data.get("reason", ""))


class LotStatusIn(Reason):
    status = serializers.ChoiceField(["ok", "review"])


@command("lots/<uuid:pk>/status", cap="stock.write", body=LotStatusIn, on="lots", summary="Poner en revisión o liberar")
def lot_status(ctx, lot, data):
    lot.status = data["status"]
    lot.save()
    return lot


@command(
    "stock-moves/<uuid:pk>/return",
    cap="stock.write",
    body=LossIn,
    on="stock-moves",
    summary="Devolver lo que no se usó",
)
def give_back(ctx, move, data):
    return services.give_back(move, data["quantity"], data["reason"])


@command(
    "stock-counts/<uuid:pk>/approve",
    cap="stock.write",
    body=Reason,
    on="stock-counts",
    summary="Aprobar la diferencia del conteo",
)
def count_approve(ctx, count, data):
    return services.approve_count(count, data["reason"])


class MonthIn(serializers.Serializer):
    year = serializers.IntegerField(min_value=2000, max_value=2100, default=lambda: date.today().year)
    month = serializers.IntegerField(min_value=1, max_value=12)


@command("depreciations/run", cap="ledger.write", body=MonthIn, summary="Registrar la depreciación del mes")
def depreciate(ctx, _, data):
    return services.depreciate(ctx.org, data["year"], data["month"])
