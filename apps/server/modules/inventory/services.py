from calendar import monthrange
from datetime import date
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import emit
from core.money import ZERO, money

from modules.lab.services import add_cost
from modules.ledger.services import Cr, Dr, post

from .models import DepreciationRun, Equipment, EquipmentUse, StockCount, StockLot, StockMove


def stock_in(
    org,
    *,
    item,
    lot,
    quantity,
    unit_cost,
    warehouse="Principal",
    in_purchase_unit=False,
    supplier=None,
    expires=None,
    bill=None,
    day=None,
):
    if quantity <= 0 or unit_cost < 0:
        raise DomainError(
            "bad_quantity", "La cantidad debe ser mayor que cero.", fields={"quantity": "Escribe una cantidad."}
        )
    value = money(quantity * unit_cost)
    if in_purchase_unit:
        quantity = quantity * item.factor
    row = StockLot.objects.filter(org=org, item=item, lot=lot, warehouse=warehouse).first() or StockLot(
        org=org, item=item, lot=lot, warehouse=warehouse, supplier=supplier, expires=expires
    )
    row.quantity += quantity
    row.value += value
    row.save()
    move = StockMove.objects.create(
        org=org, lot=row, kind="in", quantity=quantity, value=value, bill=bill, date=day or date.today()
    )
    if not (bill and bill.account and bill.account.semantic == "inventory"):
        # Without a bill booked to inventory, the goods are owed until their invoice arrives.
        post(
            org,
            move.date,
            f"Entrada de {item}",
            [Dr("inventory", value, party=supplier), Cr("accruals", value, party=supplier)],
            source=move,
        )
    return row


def _take(lot: StockLot, quantity: Decimal) -> Decimal:
    if quantity <= 0:
        raise DomainError("bad_quantity", "La cantidad debe ser mayor que cero.")
    if quantity > lot.quantity:
        raise Conflict("not_enough_stock", f"Solo hay {lot.quantity.normalize():f} {lot.item.unit} de {lot}.")
    value = lot.value if quantity == lot.quantity else money(lot.value * quantity / lot.quantity)
    lot.quantity -= quantity
    lot.value -= value
    return value


def consume(lot: StockLot, quantity: Decimal, *, order=None, day=None, reason=""):
    if lot.status != "ok":
        raise Conflict("lot_in_review", "Este lote está en revisión y no se puede usar.")
    if lot.expires and lot.expires < (day or date.today()):
        raise Conflict(
            "lot_expired",
            f"Este lote venció el {lot.expires:%d/%m/%Y}.",
            next_action="Registra la baja y usa otro lote.",
        )
    value = _take(lot, quantity)
    lot.reserved = min(lot.reserved, lot.quantity)
    lot.save()
    move = StockMove.objects.create(
        org=lot.org,
        lot=lot,
        kind="out",
        quantity=-quantity,
        value=-value,
        order=order,
        reason=reason,
        date=day or date.today(),
    )
    post(
        lot.org,
        move.date,
        f"Consumo de {lot.item}",
        [
            Dr("supplies", value, order=order, project=order.project if order and order.kind != "internal" else None),
            Cr("inventory", value),
        ],
        source=move,
    )
    if order:
        add_cost(order, "supplies", f"{lot.item} ({quantity.normalize():f} {lot.item.unit})", value, move, move.date)
    emit("stock.moved", lot)
    return move


def give_back(move: StockMove, quantity: Decimal, reason: str):
    """Unused supplies return at the cost they left with."""
    if move.kind != "out":
        raise DomainError("not_consumption", "Solo se devuelve lo que salió por consumo.")
    back = sum(
        (m.quantity for m in StockMove.objects.filter(kind="return", reason__startswith=f"[{move.pk}]")), Decimal(0)
    )
    if quantity <= 0 or quantity > -move.quantity - back:
        raise Conflict("return_exceeds", "La devolución supera lo que salió.")
    value = money(-move.value * quantity / -move.quantity)
    lot = StockLot.objects.get(pk=move.lot_id)
    lot.quantity += quantity
    lot.value += value
    lot.save()
    out = StockMove.objects.create(
        org=lot.org,
        lot=lot,
        kind="return",
        quantity=quantity,
        value=value,
        order=move.order,
        reason=f"[{move.pk}] {reason}"[:300],
    )
    post(
        lot.org,
        out.date,
        f"Devolución de {lot.item}",
        [Dr("inventory", value), Cr("supplies", value, order=move.order)],
        source=out,
    )
    if move.order:
        add_cost(move.order, "supplies", f"Devolución de {lot.item}", -value, out, out.date)
    return out


def write_off(lot: StockLot, quantity: Decimal, reason: str, kind="loss"):
    value = _take(lot, quantity)
    lot.save()
    move = StockMove.objects.create(org=lot.org, lot=lot, kind=kind, quantity=-quantity, value=-value, reason=reason)
    post(
        lot.org,
        move.date,
        f"Baja de {lot.item}: {reason}",
        [Dr("stock_loss", value), Cr("inventory", value)],
        source=move,
    )
    return move


def move_lot(lot: StockLot, quantity: Decimal, warehouse: str, reason=""):
    if warehouse == lot.warehouse:
        raise DomainError("same_place", "Elige un almacén distinto.")
    value = _take(lot, quantity)
    lot.save()
    to = StockLot.objects.filter(org=lot.org, item=lot.item, lot=lot.lot, warehouse=warehouse).first() or StockLot(
        org=lot.org, item=lot.item, lot=lot.lot, warehouse=warehouse, supplier=lot.supplier, expires=lot.expires
    )
    to.quantity += quantity
    to.value += value
    to.save()
    StockMove.objects.create(org=lot.org, lot=lot, kind="transfer", quantity=-quantity, value=-value, reason=reason)
    StockMove.objects.create(org=lot.org, lot=to, kind="transfer", quantity=quantity, value=value, reason=reason)
    return to


def reserve(lot: StockLot, quantity: Decimal):
    if quantity < 0 or quantity > lot.quantity:
        raise Conflict("not_enough_stock", f"Solo hay {lot.quantity.normalize():f} {lot.item.unit}.")
    lot.reserved = quantity
    lot.save()
    return lot


def approve_count(count: StockCount, explanation: str):
    from modules.finance.services import independent

    if count.status != "pending":
        raise Conflict("already_approved", "Este conteo ya se aprobó.")
    independent(count.org, "stock.write", current().user, count.created_by)
    lot = StockLot.objects.get(pk=count.lot_id)
    if lot.quantity != count.system:
        raise Conflict("stock_changed", "Hubo movimientos después del conteo. Cuenta de nuevo.")
    diff = count.difference
    if diff < 0:
        write_off(lot, -diff, explanation, "adjust")
    elif diff > 0:
        value = money(lot.value * diff / lot.quantity) if lot.quantity else ZERO
        lot.quantity += diff
        lot.value += value
        lot.save()
        move = StockMove.objects.create(
            org=lot.org, lot=lot, kind="adjust", quantity=diff, value=value, reason=explanation
        )
        if value:
            post(
                lot.org,
                move.date,
                f"Sobrante de {lot.item}",
                [Dr("inventory", value), Cr("stock_loss", value)],
                source=move,
            )
    count.status, count.explanation, count.approved_by = "approved", explanation, current().user
    count.save()
    return count


def use_equipment(use: EquipmentUse):
    """Management cost only: the purchase and its depreciation already reach the books by their own path."""
    if use.order:
        add_cost(use.order, "equipment", str(use), money(use.hours * use.equipment.hourly_cost), use, use.date)


def depreciate(org, year: int, month: int) -> DepreciationRun:
    if DepreciationRun.objects.filter(org=org, year=year, month=month).exists():
        raise Conflict("already_run", "La depreciación de este mes ya se registró.")
    end = date(year, month, monthrange(year, month)[1])
    lines, total = [], ZERO
    for eq in (
        Equipment.objects.filter(org=org, ownership="own", available_from__lte=end)
        .exclude(status="retired")
        .order_by("serial")
    ):
        base = eq.cost - eq.residual
        value = min(money(base / eq.life_months), base - eq.depreciated)
        if value <= 0:
            continue
        eq.depreciated += value
        eq.save()
        total += value
        lines.append({"equipment": str(eq.pk), "label": str(eq), "amount": f"{value:.2f}"})
    if not lines:
        raise DomainError("nothing_to_depreciate", "No hay equipos por depreciar en este mes.")
    run = DepreciationRun.objects.create(org=org, year=year, month=month, total=total, lines=lines)
    post(org, end, str(run), [Dr("depreciation", total), Cr("accumulated_depreciation", total)], source=run)
    return run
