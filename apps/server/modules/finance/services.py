"""Sales, purchases, collections and payments. Every function runs inside a command transaction."""

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError, on_day
from core.jobs import emit
from core.models import audit, next_number
from core.money import ZERO, cop, money
from core.permissions import approvers, can, delegated_from
from django.db.models import Sum

from modules.files.services import attachments, has_support
from modules.ledger.services import Cr, Dr, balance, post, require_open, reverse

from .bank import consume, release
from .models import (
    Advance,
    Approval,
    BankAccountVersion,
    BankLine,
    Bill,
    Deduction,
    FiscalEvent,
    Invoice,
    Loan,
    LoanInstallment,
    Party,
    PaymentIntent,
    PaymentLine,
    Settlement,
    SettlementLine,
)


# --- Purchases -----------------------------------------------------------------------------------------------------
def bill_from_document(doc, *, project=None, order=None, cost_center=None, account=None, extra=None):
    """One document backs at most one bill, whatever the number of copies received."""
    from modules.files.services import missing_fields, nit_base

    if doc.kind != "bill":
        raise DomainError("not_a_bill", "Este documento no es una factura de compra.")
    if doc.status == "compare":
        raise Conflict(
            "possible_duplicate", "Primero compara esta factura con la que se parece.", next_action="Comparar facturas"
        )
    if doc.conflicts:
        raise Conflict("document_conflict", "Los soportes no coinciden. Elige los valores correctos antes de seguir.")
    if gaps := missing_fields(doc):
        raise DomainError("incomplete_document", "Faltan datos de la factura.", fields=gaps)
    if (
        doc.customer_nit
        and doc.org.nit
        and nit_base(doc.customer_nit) != nit_base(doc.org.nit)
        and not doc.org.practice
    ):
        raise DomainError(
            "other_company",
            "Esta factura está a nombre de otra empresa.",
            fields={"customer_nit": "El NIT de quien compra no es el de tu empresa."},
        )
    supplier, _ = Party.objects.get_or_create(
        org=doc.org, nit=nit_base(doc.issuer_nit), defaults={"name": doc.issuer_name, "is_supplier": True}
    )
    if not supplier.is_supplier:
        supplier.is_supplier = True
        supplier.save()
    bill = Bill.objects.filter(document=doc).first() or Bill(org=doc.org, document=doc)
    if bill.status not in ("draft", "returned"):
        raise Conflict(
            "bill_exists",
            "Esta factura ya tiene un gasto registrado.",
            existing={"resource": "bills", "id": str(bill.pk)},
        )
    twin = Bill.objects.filter(org=doc.org, supplier=supplier, number=doc.number).exclude(status="reversed")
    if twin := twin.exclude(pk=bill.pk).first():
        raise Conflict(
            "duplicate_bill",
            f"Esta factura ya se registró el {on_day(twin.created_at)}. Puedes comparar los dos archivos.",
            next_action="Comparar facturas",
            existing={"resource": "bills", "id": str(twin.pk)},
        )
    tax = doc.tax or ZERO
    for key, value in {
        "supplier": supplier,
        "number": doc.number,
        "date": doc.issue_date,
        "due_date": doc.due_date,
        "currency": doc.currency,
        "description": doc.description,
        "total": doc.total,
        "vat": tax,
        "subtotal": doc.subtotal if doc.subtotal is not None else doc.total - tax,
        "project": project,
        "order": order,
        "cost_center": cost_center,
        "account": account,
        **(extra or {}),
    }.items():
        setattr(bill, key, value)
    bill.status = "draft"
    bill.save()
    emit("bill.drafted", bill, key="draft")
    return bill


def bill_gaps(bill) -> dict:
    out = {}
    if bill.subtotal + bill.vat != bill.total:
        out["total"] = "El valor antes de impuestos más el IVA no suma el total."
    if not (bill.project or bill.order or bill.cost_center):
        out["project"] = "Elige el proyecto, la orden o el centro de costo que asume el gasto."
    if bill.support_type != "invoice" and not bill.support_reason:
        out["support_reason"] = "Explica por qué no hay factura electrónica."
    if bill.supplier.must_invoice == "yes" and bill.support_type != "invoice":
        out["support_type"] = "Este proveedor está obligado a facturar. Pídele la factura."
    if bill.withholding and not bill.withholding_support:
        out["withholding_support"] = "Indica la regla o el soporte de la retención."
    if bill.withholding > bill.total:
        out["withholding"] = "Las retenciones no pueden superar el total."
    if bill.currency != "COP":
        out["currency"] = "Registra el valor en pesos y conserva la moneda original en el soporte."
    # An unset due date reads as "due on receipt"; the person sees it on the review screen.
    return out


def submit_bill(bill):
    if bill.status not in ("draft", "returned"):
        raise Conflict("not_draft", "Este gasto ya se envió a revisión.")
    if gaps := bill_gaps(bill):
        raise DomainError("incomplete_bill", "Faltan datos para enviar a revisión.", fields=gaps)
    if not has_support(bill, "conformity"):
        raise DomainError(
            "conformity_missing",
            "Adjunta la conformidad de quien recibió el bien o servicio.",
            fields={"conformity": "Sube una foto, un correo o un acta de recibido."},
        )
    bill.status, bill.submitted_by = "review", current().user
    bill.save()
    if bill.document:
        bill.document.status = "registered"
        bill.document.save()
    emit("bill.submitted", bill)
    return bill


def independent(org, cap, actor, *authors):
    """Segregation of duties. The author, or someone acting for the author, never approves their own work."""
    blocked = {a.pk for a in authors if a}
    if actor.pk in blocked or delegated_from(current().membership, cap) & blocked:
        others = approvers(org, cap, blocked)
        raise Conflict(
            "own_work",
            "Otra persona debe revisar lo que tú preparaste.",
            next_action=f"Pídele la revisión a {others[0].user}."
            if others
            else "No hay otra persona con este permiso. Exporta la instrucción para revisarla por fuera y registra la evidencia.",
        )


def post_bill(bill, single_reviewer_reason=""):
    org, user = bill.org, current().user
    if bill.status != "review":
        raise Conflict("not_in_review", "Este gasto no está listo para revisar.")
    if gaps := bill_gaps(bill):
        raise DomainError("incomplete_bill", "Faltan datos para aprobar este gasto.", fields=gaps)
    if approvers(org, "bill.post", {bill.submitted_by_id}):
        independent(org, "bill.post", user, bill.submitted_by)
    elif bill.submitted_by_id == user.pk and not single_reviewer_reason:
        raise DomainError(
            "single_reviewer",
            "Eres la única persona que puede revisar. Escribe por qué confirmas tu propio registro.",
            fields={"reason": "Quedará en el historial que no hubo segunda revisión."},
        )
    dims = {"party": bill.supplier, "project": bill.project, "cost_center": bill.cost_center, "order": bill.order}
    target = bill.account or ("subcontract" if (bill.project or bill.order) else "admin_services")
    cost = bill.subtotal + (ZERO if bill.vat_deductible else bill.vat)
    lines = []
    if bill.accrual:
        if bill.accrual.status != "open" or bill.accrual.party_id != bill.supplier_id:
            raise Conflict("accrual_used", "Ese costo estimado ya se cruzó con otra factura o es de otro proveedor.")
        est = bill.accrual.amount
        lines.append(Dr("accruals", est, **dims))
        lines += [Dr(target, cost - est, **dims)] if cost > est else [Cr(target, est - cost, **dims)]
    else:
        lines.append(Dr(target, cost, **dims))
    if bill.vat_deductible:
        lines.append(Dr("vat_deductible", bill.vat, party=bill.supplier))
    lines += [
        Cr("suppliers", bill.total - bill.withholding, party=bill.supplier),
        Cr("withholdings_payable", bill.withholding, party=bill.supplier),
    ]
    post(org, bill.date, f"Compra a {bill.supplier}, factura {bill.number}", lines, source=bill)
    if bill.accrual:
        bill.accrual.status = "consumed"
        bill.accrual.save()
    bill.status, bill.reviewed_by = "posted", user
    bill.review_note = single_reviewer_reason
    bill.due_date = bill.due_date or bill.date
    bill.save()
    if bill.order:
        from modules.lab.services import add_cost

        # The invoice updates the estimate's own cost row, so the order never carries both.
        add_cost(bill.order, "third", f"{bill}", cost, bill.accrual or bill, bill.date)
    emit("bill.posted", bill)
    return bill


def return_bill(bill, reason):
    if bill.status != "review":
        raise Conflict("not_in_review", "Este gasto no está en revisión.")
    bill.status, bill.review_note = "returned", reason
    bill.save()
    emit("bill.returned", bill)
    return bill


def reverse_bill(bill, reason, day):
    if bill.status != "posted":
        raise Conflict("not_posted", "Solo se corrigen gastos contabilizados.")
    if bill.settled or bill.notes.filter(posted=True).exists():
        raise Conflict("bill_in_use", "Este gasto ya tiene pagos o notas. Deshaz esos cruces primero.")
    if PaymentLine.objects.filter(bill=bill).exclude(intent__status__in=["cancelled", "returned"]).exists():
        raise Conflict("bill_in_use", "Hay un pago en curso para este gasto. Cancélalo primero.")
    reverse(entry_of(bill), day, reason)
    if bill.accrual:
        bill.accrual.status = "open"
        bill.accrual.save()
    if bill.order:
        from modules.lab.services import add_cost

        estimate = bill.accrual.amount if bill.accrual else ZERO
        add_cost(bill.order, "third", f"{bill} (corregida)", estimate, bill.accrual or bill, bill.date)
    document = bill.document
    bill.status, bill.review_note, bill.accrual, bill.document = "reversed", reason, None, None
    bill.save()
    if document:  # The evidence goes back to review so the correction starts from the same original.
        document.status = "review"
        document.save()
    return bill


def entry_of(obj, purpose="post"):
    from modules.ledger.models import JournalEntry

    return JournalEntry.objects.filter(
        org=obj.org, source_model=obj._meta.label_lower, source_id=obj.pk, purpose=purpose
    ).first()


# --- Sales ---------------------------------------------------------------------------------------------------------
def set_lines(invoice, lines: list[dict]):
    from .models import InvoiceLine

    if invoice.prep_status not in ("draft", "ready"):
        raise Conflict("invoice_issued", "Esta factura ya se emitió. Corrígela con una nota.")
    invoice.lines.all().delete()
    subtotal = vat = ZERO
    for x in lines:
        amount = money(x["quantity"] * x["unit_price"])
        tax = money(amount * x.get("vat_rate", ZERO) / 100)
        InvoiceLine.objects.create(invoice=invoice, amount=amount, vat=tax, **x)
        subtotal, vat = subtotal + amount, vat + tax
    invoice.subtotal, invoice.vat, invoice.total = subtotal, vat, subtotal + vat
    invoice.save()
    return invoice


def invoice_gaps(inv) -> dict:
    out = {}
    if inv.total <= 0:
        out["lines"] = "Agrega al menos un concepto con valor."
    if inv.subtotal + inv.vat != inv.total:
        out["total"] = "Los valores no suman el total."
    if not inv.municipality:
        out["municipality"] = "Falta confirmar en qué municipio se prestó el servicio. Guardamos tu borrador."
    if not inv.vat_basis:
        out["vat_basis"] = "Indica quién definió el IVA y con qué sustento."
    if not inv.operation_date:
        out["operation_date"] = "Indica cuándo terminó el servicio."
    if inv.payment_method == "credit" and not inv.due_date:
        out["due_date"] = "Indica la fecha de vencimiento."
    if inv.order and inv.order.kind == "internal":
        out["order"] = "Este trabajo se incluirá en el costo del proyecto. No se creará otra venta."
    if inv.planned_deductions > inv.total:
        out["deductions"] = "Los descuentos superan el total de la factura."
    return out


def prepare_invoice(inv):
    if inv.prep_status not in ("draft", "ready"):
        raise Conflict("invoice_issued", "Esta factura ya se emitió.")
    if gaps := invoice_gaps(inv):
        raise DomainError("incomplete_invoice", "Faltan datos para preparar la factura.", fields=gaps)
    inv.prep_status = "ready"
    inv.save()
    return inv


def register_issued(inv, number, cufe, fiscal_status, day=None):
    """Record an invoice issued by an authorized tool; Cauce never claims to have issued it."""
    if inv.prep_status != "ready":
        raise Conflict("not_ready", "Primero revisa y prepara la factura.")
    if Invoice.objects.filter(org=inv.org, number=number).exclude(pk=inv.pk).exists():
        raise Conflict(
            "duplicate_number", "Ya existe una factura con ese número.", fields={"number": "Número repetido."}
        )
    inv.number, inv.cufe, inv.fiscal_status, inv.prep_status = number, cufe, fiscal_status, "issued"
    inv.date = day or inv.date
    inv.save()
    FiscalEvent.objects.create(org=inv.org, invoice=inv, kind="validated" if cufe else "prepared", reference=cufe[:160])
    return post_invoice(inv)


def post_invoice(inv):
    """Receivable versus revenue. Revenue already recognized for the same scope is reclassified, never repeated."""
    from modules.projects.models import RevenueRecognition

    if inv.posted:
        return inv
    left, consumed = inv.subtotal, ZERO
    recognitions = RevenueRecognition.objects.none()
    if inv.project:
        recognitions = RevenueRecognition.objects.filter(org=inv.org, project=inv.project, posted=True).order_by(
            "date", "id"
        )
        if inv.claim:
            recognitions = recognitions.filter(claim__in=[inv.claim, None])
    for rec in recognitions:
        take = min(left, rec.amount - rec.billed)
        if take > 0:
            rec.billed += take
            rec.save()
            left, consumed = left - take, consumed + take
    dims = {"party": inv.party, "project": inv.project, "order": inv.order}
    post(
        inv.org,
        inv.date,
        f"Venta a {inv.party}, factura {inv.number}",
        [
            Dr("customers", inv.total, **dims),
            Cr("unbilled", consumed, memo="Ingreso reconocido antes de facturar", **dims),
            Cr("revenue", left, **dims),
            Cr("vat_payable", inv.vat, party=inv.party),
        ],
        source=inv,
    )
    inv.posted = True
    inv.save()
    emit("invoice.posted", inv)
    return inv


def post_note(note):
    if note.posted:
        raise Conflict("already_posted", "Esta nota ya se contabilizó.")
    if note.total <= 0:
        raise DomainError("empty_note", "La nota debe tener valor.")
    if note.invoice:
        inv = note.invoice
        if note.total > inv.balance:
            raise Conflict("note_exceeds", f"La nota supera el saldo de la factura, que es {cop(inv.balance)}.")
        if note.subtotal > inv.subtotal or note.vat > inv.vat:
            raise Conflict("note_exceeds", "La nota supera los valores de la factura original.")
        dims = {"party": inv.party, "project": inv.project, "order": inv.order}
        lines = [
            Dr("revenue", note.subtotal, **dims),
            Dr("vat_payable", note.vat, party=inv.party),
            Cr("customers", note.total, **dims),
        ]
        inv.settled += note.total
        inv.save()
    else:
        bill = note.bill
        if note.total > bill.balance:
            raise Conflict("note_exceeds", f"La nota supera el saldo por pagar, que es {cop(bill.balance)}.")
        original = entry_of(bill).lines.filter(debit__gt=0).exclude(account__semantic="vat_deductible").first()
        dims = {"party": bill.supplier, "project": bill.project, "order": bill.order, "cost_center": bill.cost_center}
        cost = note.subtotal + (ZERO if bill.vat_deductible else note.vat)
        lines = [
            Dr("suppliers", note.total, party=bill.supplier),
            Cr(original.account, cost, **dims),
            Cr("vat_deductible", note.total - cost, party=bill.supplier),
        ]
        bill.settled += note.total
        bill.save()
    post(note.org, note.date, f"Nota {note.number}: {note.reason}", lines, source=note)
    note.posted = True
    note.save()
    return note


# --- Advances ------------------------------------------------------------------------------------------------------
def post_advance(adv):
    if adv.posted:
        return adv
    own = adv.bank_account.ledger_account
    dims = {"party": adv.party, "project": adv.project}
    if adv.received:
        lines = [Dr(own, adv.amount), Cr("customer_advances", adv.amount, **dims)]
    else:
        lines = [Dr("advances_paid", adv.amount, **dims), Cr(own, adv.amount)]
    post(adv.org, adv.date, f"{adv.get_nature_display()}: {adv.party}", lines, source=adv)
    adv.posted = True
    adv.save()
    emit("advance.posted", adv)
    return adv


def advance_available(adv, excluding=None) -> Decimal:
    """Balance minus what other invoices already plan to take, so it is never promised twice."""
    planned = Deduction.objects.filter(advance=adv, applied=False)
    if excluding:
        planned = planned.exclude(pk=excluding.pk)
    return adv.balance - (planned.aggregate(s=Sum("amount"))["s"] or ZERO)


def check_deduction(d: Deduction):
    if d.applied:
        raise Conflict("deduction_applied", "Este descuento ya se aplicó.")
    if d.kind == "advance":
        if not d.advance:
            raise DomainError(
                "advance_required", "Elige qué anticipo se descuenta.", fields={"advance": "Elige el anticipo."}
            )
        if d.advance.party_id != d.invoice.party_id:
            raise DomainError(
                "advance_party", "El anticipo es de otro cliente.", fields={"advance": "Elige uno del mismo cliente."}
            )
        if d.amount > advance_available(d.advance, d if not d._state.adding else None):
            raise Conflict(
                "advance_exceeded", f"Del anticipo solo quedan {cop(advance_available(d.advance, d))} disponibles."
            )
    others = d.invoice.deductions.filter(applied=False).exclude(pk=d.pk).aggregate(s=Sum("amount"))["s"] or ZERO
    room = (d.invoice.balance if d.invoice.posted else d.invoice.total) - others
    if d.invoice.total and d.amount > room:
        raise DomainError("deduction_exceeds", f"Los descuentos no pueden superar {cop(room)}.")


# --- Settlement ----------------------------------------------------------------------------------------------------
def settlement_preview(inv: Invoice, allocations: list[dict]) -> dict:
    """Recalculate everything from the books. The client's figures are only a request."""
    cash, kinds, errors = ZERO, {}, {}
    for i, a in enumerate(allocations):
        kinds[a["kind"]] = kinds.get(a["kind"], ZERO) + a["amount"]
        if a["kind"] == "cash":
            line = BankLine.objects.filter(org=inv.org, pk=a["source_id"], amount__gt=0).first()
            if line is None or a["amount"] > line.remaining:
                errors[f"allocations.{i}"] = "Ese movimiento bancario no tiene ese valor disponible."
            cash += a["amount"]
        else:
            d = inv.deductions.filter(pk=a["source_id"], kind=a["kind"], applied=False, amount=a["amount"]).first()
            if d is None:
                errors[f"allocations.{i}"] = "Este descuento no tiene un soporte vigente por ese valor."
            elif d.kind == "advance" and d.amount > d.advance.balance:
                errors[f"allocations.{i}"] = "El anticipo no tiene saldo suficiente."
    applied = sum(kinds.values(), ZERO)
    if applied > inv.balance:
        errors["allocations"] = f"Intentas aplicar {cop(applied)} y la factura solo debe {cop(inv.balance)}."
    expected = inv.expected_cash
    left = expected - cash
    message = "El valor recibido es exactamente el que esperabas."
    if left > 0:
        message = f"Esperabas {cop(expected)} y entraron {cop(cash)}. Quedan {cop(left)} por aclarar."
    elif left < 0:
        message = f"Esperabas {cop(expected)} y entraron {cop(cash)}. Sobran {cop(-left)}."
    return {
        "invoice_total": inv.total,
        "balance": inv.balance,
        "expected_cash": expected,
        "cash": cash,
        "difference": left,
        "guarantee": kinds.get("contract_guarantee", ZERO),
        "by_kind": kinds,
        "balance_after": inv.balance - applied,
        "message": message,
        "errors": errors,
    }


def default_allocations(inv: Invoice, line: BankLine) -> list[dict]:
    pending = [{"kind": d.kind, "amount": d.amount, "source_id": d.pk} for d in inv.deductions.filter(applied=False)]
    room = inv.expected_cash
    return [{"kind": "cash", "amount": min(line.remaining, room), "source_id": line.pk}] + pending


ACCOUNT_OF = {
    "advance": "customer_advances",
    "income_withholding": "withholdings_receivable",
    "vat_withholding": "withholdings_receivable",
    "municipal_withholding": "withholdings_receivable",
    "contract_guarantee": "guarantees",
    "stamp": "admin_services",
    "other": "admin_services",
}


def settle(inv: Invoice, allocations: list[dict], day: date | None = None) -> Settlement:
    if not inv.posted:
        raise Conflict("invoice_not_posted", "Esta factura todavía no está contabilizada.")
    check = settlement_preview(inv, allocations)
    if check["errors"]:
        raise DomainError("invalid_allocation", "No se puede aplicar este abono.", fields=check["errors"])
    lines = {a["source_id"]: BankLine.objects.get(pk=a["source_id"]) for a in allocations if a["kind"] == "cash"}
    day = day or (max(x.date for x in lines.values()) if lines else date.today())
    out = Settlement.objects.create(
        org=inv.org, number=next_number(inv.org, "receipt", "RC-"), date=day, direction="in", party=inv.party
    )
    dims = {"party": inv.party, "project": inv.project, "order": inv.order}
    entry, total = [], ZERO
    for a in allocations:
        amount = a["amount"]
        row = SettlementLine(settlement=out, kind=a["kind"], amount=amount, invoice=inv)
        if a["kind"] == "cash":
            line = lines[a["source_id"]]
            consume(line, amount, "collection")
            row.bank_line, row.bank_account = line, line.bank_account
            entry.append(Dr(line.bank_account.ledger_account, amount, memo=line.description))
        else:
            d = inv.deductions.get(pk=a["source_id"])
            if d.advance:
                adv = Advance.objects.get(pk=d.advance_id)
                adv.applied += amount
                adv.save()
                row.advance = adv
            d.applied = True
            d.save()
            row.deduction = d
            entry.append(Dr(ACCOUNT_OF[d.kind], amount, memo=d.support, **dims))
        row.save()
        total += amount
    post(
        inv.org,
        day,
        f"Recaudo de {inv.party}, factura {inv.number}",
        entry + [Cr("customers", total, **dims)],
        source=out,
    )
    inv.settled += total
    inv.save()
    emit("settlement.confirmed", out)
    return out


def undo_settlement(s: Settlement, reason: str):
    if s.status != "confirmed":
        raise Conflict("already_undone", "Este cruce ya se deshizo.")
    require_open(s.org, s.date)
    if s.lines.filter(deduction__released__gt=0).exists():
        raise Conflict(
            "guarantee_released", "La garantía de este recaudo ya se devolvió. Deshaz esa devolución primero."
        )
    reverse(entry_of(s), s.date, reason)
    for x in s.lines.all():
        if x.bank_line:
            release(BankLine.objects.get(pk=x.bank_line_id), x.amount)
        if x.invoice:
            inv = Invoice.objects.get(pk=x.invoice_id)
            inv.settled -= x.amount
            inv.save()
        if x.bill:
            bill = Bill.objects.get(pk=x.bill_id)
            bill.settled -= x.amount
            bill.save()
        if x.advance:
            adv = Advance.objects.get(pk=x.advance_id)
            adv.applied -= x.amount
            adv.save()
        if x.deduction:
            d = Deduction.objects.get(pk=x.deduction_id)
            d.applied = False
            d.save()
    s.status, s.reason = "reversed", reason
    s.save()
    audit("settlement.undo", s, reason=reason)
    return s


def apply_supplier_advance(adv: Advance, bill: Bill, amount: Decimal):
    if adv.nature != "supplier" or adv.party_id != bill.supplier_id:
        raise DomainError("advance_party", "Ese anticipo no es de este proveedor.")
    if amount <= 0 or amount > adv.balance:
        raise Conflict("advance_exceeded", f"Del anticipo solo quedan {cop(adv.balance)}.")
    if amount > bill.balance:
        raise Conflict("bill_exceeded", f"La factura solo debe {cop(bill.balance)}.")
    s = Settlement.objects.create(
        org=bill.org,
        number=next_number(bill.org, "receipt", "RC-"),
        date=date.today(),
        direction="out",
        party=bill.supplier,
    )
    SettlementLine.objects.create(settlement=s, kind="advance", amount=amount, bill=bill, advance=adv)
    post(
        bill.org,
        s.date,
        f"Cruce de anticipo con factura {bill.number}",
        [Dr("suppliers", amount, party=bill.supplier), Cr("advances_paid", amount, party=bill.supplier)],
        source=s,
    )
    adv.applied += amount
    adv.save()
    bill.settled += amount
    bill.save()
    return s


def apply_customer_advance(adv: Advance, inv: Invoice, amount: Decimal, support: str):
    """Direct application without cash, for example at the final account of a contract."""
    d = Deduction(org=inv.org, invoice=inv, kind="advance", advance=adv, amount=amount, support=support)
    check_deduction(d)
    d.save()
    return settle(inv, [{"kind": "advance", "amount": amount, "source_id": d.pk}], date.today())


def release_guarantee(d: Deduction, line: BankLine, amount: Decimal):
    if d.kind != "contract_guarantee" or not d.applied:
        raise DomainError("not_a_guarantee", "Este descuento no es una garantía por recuperar.")
    if amount > d.amount - d.released:
        raise Conflict("guarantee_exceeded", f"De la garantía solo quedan {cop(d.amount - d.released)}.")
    if line.amount < 0:
        raise DomainError("wrong_direction", "La devolución de una garantía entra al banco.")
    consume(line, amount, "guarantee")
    d.released += amount
    d.save()
    post(
        d.org,
        line.date,
        f"Devolución de garantía, factura {d.invoice.number}",
        [
            Dr(line.bank_account.ledger_account, amount),
            Cr("guarantees", amount, party=d.invoice.party, project=d.invoice.project),
        ],
        source=line,
        purpose=f"guarantee-{line.version}",
    )
    return d


# --- Payments ------------------------------------------------------------------------------------------------------
def payment_digest(p: PaymentIntent) -> str:
    """Everything an approver relies on. Any change produces a different digest and voids approvals."""
    b = p.beneficiary
    data = [
        str(p.party_id),
        str(b.pk),
        b.account_number,
        b.bank,
        b.holder_id,
        f"{p.amount:.2f}",
        p.currency,
        p.concept,
        str(p.bank_account_id),
        sorted((str(x.bill_id), f"{x.amount:.2f}") for x in p.lines.all()),
    ]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def valid_approvals(p):
    digest = payment_digest(p)
    return [a for a in p.approvals.filter(valid=True).select_related("user") if a.digest == digest]


def policy(org, key, default="0") -> Decimal:
    return Decimal(str(org.policies.get(key) or default))


def approvals_needed(p) -> int:
    double = policy(p.org, "second_approval_over")
    risky = not PaymentIntent.objects.filter(
        org=p.org, beneficiary=p.beneficiary, status__in=["confirmed", "reconciled"]
    ).exists()
    over = double and p.amount > double
    return 2 if over or (risky and p.org.policies.get("double_check_new_beneficiary")) else 1


def payment_alerts(p) -> list[str]:
    out = []
    if p.beneficiary.status != "verified":
        out.append("La cuenta del beneficiario no se ha verificado por un canal conocido.")
    paid = PaymentIntent.objects.filter(org=p.org, beneficiary=p.beneficiary, status__in=["confirmed", "reconciled"])
    if not paid.exists():
        out.append("Es la primera vez que se paga a esta cuenta.")
    if p.beneficiary.holder_id != p.party.nit:
        out.append("El titular de la cuenta no coincide con el NIT del beneficiario.")
    twin = PaymentIntent.objects.filter(org=p.org, party=p.party, amount=p.amount).exclude(pk=p.pk)
    if (
        twin.exclude(status__in=["cancelled", "returned"])
        .filter(created_at__date__gte=date.today() - timedelta(30))
        .exists()
    ):
        out.append("Hay otro pago reciente a este beneficiario por el mismo valor.")
    return out + [
        f"La factura {x.bill.number} tiene una observación: {x.bill.dispute}" for x in p.lines.all() if x.bill.dispute
    ]


def prepare_payment(
    org, *, bills: list[dict], bank_account, beneficiary, concept, due_date=None, party=None, amount=None, source=None
):
    if beneficiary.status == "replaced":
        raise DomainError(
            "old_account", "Esa cuenta ya fue reemplazada.", fields={"beneficiary": "Elige la cuenta vigente."}
        )
    party = party or beneficiary.party
    if beneficiary.party_id != party.pk:
        raise DomainError("wrong_beneficiary", "La cuenta no es del beneficiario elegido.")
    total = ZERO
    for item in bills:
        bill, value = item["bill"], item["amount"]
        if bill.supplier_id != party.pk:
            raise DomainError("mixed_suppliers", "Prepara un pago por cada proveedor.")
        busy = PaymentLine.objects.filter(bill=bill, intent__status__in=["prepared", "approved", "sent", "unknown"])
        reserved = busy.aggregate(s=Sum("amount"))["s"] or ZERO
        if value <= 0 or value > bill.balance - reserved:
            raise Conflict(
                "payment_exceeds",
                f"De la factura {bill.number} solo se pueden pagar {cop(bill.balance - reserved)}. "
                "Puede haber otro pago en curso.",
                existing={"resource": "bills", "id": str(bill.pk)},
            )
        total += value
    if not bills:
        total = amount or ZERO
    if total <= 0:
        raise DomainError("empty_payment", "El pago debe tener valor.")
    p = PaymentIntent.objects.create(
        org=org,
        number=next_number(org, "payment", "PG-"),
        party=party,
        beneficiary=beneficiary,
        bank_account=bank_account,
        amount=total,
        concept=concept,
        due_date=due_date,
        prepared_by=current().user,
        source_model=source._meta.label_lower if source is not None else "",
        source_id=getattr(source, "pk", None),
    )
    PaymentLine.objects.bulk_create(PaymentLine(intent=p, bill=i["bill"], amount=i["amount"]) for i in bills)
    emit("payment.prepared", p)
    return p


def change_payment(p, *, beneficiary=None, amount=None, concept=None, bank_account=None, reason=""):
    if p.status not in ("prepared", "approved"):
        raise Conflict("payment_sent", "Este pago ya se envió y no se puede cambiar.")
    if amount is not None and p.lines.exists():
        if p.lines.count() > 1:
            raise DomainError("split_payment", "Cancela este pago y prepara otro con los nuevos valores.")
        line = p.lines.select_related("bill").get()
        if amount <= 0 or amount > line.bill.balance:
            raise Conflict("payment_exceeds", f"La factura solo debe {cop(line.bill.balance)}.")
        line.amount = amount
        line.save()
    before, voided = payment_digest(p), False
    if beneficiary is not None:
        if beneficiary.party_id != p.party_id:
            raise DomainError("wrong_beneficiary", "La cuenta no es del beneficiario del pago.")
        p.beneficiary = beneficiary
    p.amount = amount if amount is not None else p.amount
    p.concept, p.bank_account = concept or p.concept, bank_account or p.bank_account
    if payment_digest(p) != before or amount is not None:
        p.approvals.update(valid=False)
        p.status, p.prepared_by = "prepared", current().user
        audit("payment.approvals_void", p, reason=reason or "Cambió el contenido del pago")
        voided = True
    p.save()
    if voided:
        emit("payment.changed", p)
    return p


def approve_payment(p):
    ctx = current()
    if p.status != "prepared":
        raise Conflict("not_prepared", "Este pago no está esperando aprobación.")
    if not can(ctx.membership, "payment.approve", p.amount):
        raise DomainError("over_limit", "Este pago supera el monto que puedes aprobar.", status=403)
    independent(p.org, "payment.approve", ctx.user, p.prepared_by)
    if p.beneficiary.status != "verified":
        raise Conflict(
            "unverified_account", "Primero hay que verificar la cuenta del beneficiario por un canal conocido."
        )
    if any(a.user_id == ctx.user.pk for a in valid_approvals(p)):
        raise Conflict("already_approved", "Ya aprobaste este pago. Falta otra persona.")
    limit = policy(p.org, "daily_payment_limit")
    if limit:
        today = PaymentIntent.objects.filter(
            org=p.org, status__in=["approved", "sent", "unknown", "confirmed"], updated_at__date=date.today()
        )
        used = today.aggregate(s=Sum("amount"))["s"] or ZERO
        if used + p.amount > limit:
            raise Conflict("daily_limit", f"El límite diario es {cop(limit)} y hoy ya hay {cop(used)} aprobados.")
    Approval.objects.create(intent=p, user=ctx.user, digest=payment_digest(p))
    if len(valid_approvals(p)) >= approvals_needed(p):
        p.status = "approved"
    p.save()
    emit("payment.approved", p)
    return p


def mark_sent(p):
    """Permission and approvals are checked again at execution time, not only when approved."""
    if p.status != "approved":
        raise Conflict("not_approved", "Este pago necesita aprobación antes de enviarse.")
    good = [a for a in valid_approvals(p) if any(m.user_id == a.user_id for m in approvers(p.org, "payment.approve"))]
    if len(good) < approvals_needed(p):
        p.status = "prepared"
        p.save()
        raise Conflict("approval_void", "La aprobación ya no es válida porque el pago cambió. Pide una nueva revisión.")
    p.status = "sent"
    p.save()
    return p


def confirm_payment(p, day: date, receipt: str):
    """Books move once, when there is proof that money left the bank."""
    if p.status in ("confirmed", "reconciled"):
        return p
    if p.status not in ("sent", "unknown"):
        raise Conflict("not_sent", "Este pago no se ha enviado.")
    own = p.bank_account.ledger_account
    if p.lines.exists():
        s = Settlement.objects.create(
            org=p.org, number=next_number(p.org, "receipt", "RC-"), date=day, direction="out", party=p.party
        )
        for x in p.lines.select_related("bill"):
            bill = Bill.objects.get(pk=x.bill_id)
            if x.amount > bill.balance:
                raise Conflict("payment_exceeds", f"La factura {bill.number} ya no debe ese valor.")
            SettlementLine.objects.create(
                settlement=s, kind="cash", amount=x.amount, bill=bill, bank_account=p.bank_account
            )
            bill.settled += x.amount
            bill.save()
        debit = [Dr("suppliers", p.amount, party=p.party)]
    else:
        target = {"payroll.payrollrun": "salaries_payable", "compliance.filing": "taxes_payable"}.get(p.source_model)
        if p.source_model == "finance.expense":
            target = "suppliers"
        if target is None:
            raise DomainError("no_source", "Este pago no tiene un documento que lo sustente.")
        debit = [Dr(target, p.amount, party=p.party)]
    post(p.org, day, f"Pago {p.number} a {p.party}", debit + [Cr(own, p.amount)], source=p, purpose="pay")
    p.status, p.receipt, p.executed_at = "confirmed", receipt[:160], day
    p.save()
    emit("payment.confirmed", p)
    return p


def payment_returned(p, day: date, reason: str):
    if p.status not in ("sent", "unknown", "confirmed", "reconciled"):
        raise Conflict("not_sent", "Este pago no se ha enviado.")
    if p.status in ("confirmed", "reconciled"):
        reverse(entry_of(p, "pay"), day, f"Pago devuelto: {reason}")
        for x in p.lines.all():
            bill = Bill.objects.get(pk=x.bill_id)
            bill.settled -= x.amount
            bill.save()
    p.status = "returned"
    p.save()
    audit("payment.returned", p, reason=reason)
    return p


def reconcile_payment(p, line: BankLine):
    if p.status not in ("sent", "unknown", "confirmed"):
        raise Conflict("not_payable", "Este pago no está esperando conciliación.")
    if line.amount != -p.amount or line.bank_account_id != p.bank_account_id:
        raise DomainError("mismatch", "El movimiento no coincide con el valor o el banco del pago.")
    if p.status != "confirmed":  # The statement itself is the proof that was missing.
        p = confirm_payment(p, line.date, f"Extracto: {line.reference or line.description}")
    consume(line, p.amount, "payment")
    p.status = "reconciled"
    p.save()
    return p


def pay_from_statement(line: BankLine, allocations: list[dict]):
    """Register payments that already happened outside: the statement line is the evidence."""
    total = sum((a["amount"] for a in allocations), ZERO)
    if line.amount > 0 or not allocations:
        raise DomainError("wrong_direction", "Elige una salida de dinero y al menos una factura.")
    party = allocations[0]["bill"].supplier
    s = Settlement.objects.create(
        org=line.org, number=next_number(line.org, "receipt", "RC-"), date=line.date, direction="out", party=party
    )
    for a in allocations:
        bill = a["bill"]
        if bill.supplier_id != party.pk or a["amount"] <= 0 or a["amount"] > bill.balance:
            raise Conflict("payment_exceeds", f"La factura {bill.number} no admite ese valor.")
        if PaymentLine.objects.filter(
            bill=bill, intent__status__in=["prepared", "approved", "sent", "unknown"]
        ).exists():
            raise Conflict(
                "payment_in_progress", f"Hay un pago en curso para la factura {bill.number}. Concílialo o cancélalo."
            )
        SettlementLine.objects.create(
            settlement=s, kind="cash", amount=a["amount"], bill=bill, bank_line=line, bank_account=line.bank_account
        )
        bill.settled += a["amount"]
        bill.save()
    consume(line, total, "supplier_payment")
    post(
        line.org,
        line.date,
        f"Pago a {party} según extracto",
        [Dr("suppliers", total, party=party), Cr(line.bank_account.ledger_account, total)],
        source=s,
    )
    return s


def verify_account(acc: BankAccountVersion, how: str):
    if acc.status != "pending":
        raise Conflict("not_pending", "Esta cuenta no está por verificar.")
    independent(acc.org, "payment.approve", current().user, acc.created_by)
    for old in BankAccountVersion.objects.filter(party=acc.party, status="verified"):
        old.status = "replaced"
        old.save()
    acc.status, acc.verified_by, acc.verification = "verified", current().user, how
    acc.save()
    return acc


# --- Expenses, petty cash, loans ------------------------------------------------------------------------------------
def submit_expense(e):
    if e.status not in ("draft", "rejected"):
        raise Conflict("not_draft", "Este gasto ya se envió.")
    gaps = {}
    if not attachments(e).exists():
        gaps["support"] = "Adjunta el recibo o una foto."
    if not (e.project or e.order or e.cost_center or e.is_personal):
        gaps["project"] = "Elige el proyecto, la orden o el centro de costo."
    if e.kind == "card" and not e.bank_account:
        gaps["bank_account"] = "Elige la tarjeta."
    if gaps:
        raise DomainError("incomplete_expense", "Faltan datos para enviar el gasto.", fields=gaps)
    e.status, e.submitted_by = "review", current().user
    e.save()
    emit("expense.submitted", e)
    return e


def approve_expense(e):
    if e.status != "review":
        raise Conflict("not_in_review", "Este gasto no está por aprobar.")
    independent(e.org, "expense.approve", current().user, e.submitted_by)
    dims = {"party": e.person, "project": e.project, "order": e.order, "cost_center": e.cost_center}
    if e.advance:
        if e.amount > e.advance.balance or e.advance.party_id != e.person_id:
            raise Conflict("advance_exceeded", f"Del avance solo quedan {cop(e.advance.balance)} por legalizar.")
        credit = Cr("advances_paid", e.amount, party=e.person, project=e.advance.project)
        e.advance.applied += e.amount
        e.advance.save()
    elif e.kind == "petty":
        if e.amount > balance(e.org, "petty_cash"):
            raise Conflict("petty_cash_exceeded", "La caja menor no tiene ese saldo.")
        credit = Cr("petty_cash", e.amount)
    elif e.kind == "card":
        credit = Cr(e.bank_account.ledger_account, e.amount, party=e.person)
    else:
        credit = Cr("suppliers", e.amount, party=e.person)
    debit = Dr(
        "employee_receivable" if e.is_personal else "travel" if (e.project or e.order) else "admin_services",
        e.amount,
        **dims,
    )
    post(e.org, e.date, f"{e.get_kind_display()}: {e.description}", [debit, credit], source=e)
    e.status = "approved"
    e.save()
    return e


def return_advance(adv: Advance, line: BankLine, amount: Decimal):
    if adv.received or amount <= 0 or amount > adv.balance:
        raise Conflict("advance_exceeded", f"Del avance solo quedan {cop(adv.balance)} por devolver.")
    consume(line, amount, "advance_return")
    adv.applied += amount
    adv.save()
    post(
        adv.org,
        line.date,
        f"Devolución de avance de {adv.party}",
        [
            Dr(line.bank_account.ledger_account, amount),
            Cr("advances_paid", amount, party=adv.party, project=adv.project),
        ],
        source=line,
        purpose=f"advance-return-{line.version}",
    )
    return adv


def fund_petty_cash(org, bank_account, amount: Decimal, day: date):
    return post(
        org, day, "Reposición de caja menor", [Dr("petty_cash", amount), Cr(bank_account.ledger_account, amount)]
    )


def post_loan(loan: Loan, line: BankLine):
    if line.amount != loan.principal:
        raise DomainError("mismatch", "El desembolso no coincide con el capital del crédito.")
    consume(line, loan.principal, "loan")
    return post(
        loan.org,
        line.date,
        f"Desembolso {loan}",
        [Dr(line.bank_account.ledger_account, loan.principal), Cr("loans", loan.principal, party=loan.lender)],
        source=loan,
    )


def pay_installment(q: LoanInstallment, line: BankLine):
    if q.paid:
        raise Conflict("already_paid", "Esta cuota ya está pagada.")
    if -line.amount != q.total:
        raise DomainError("mismatch", f"La cuota suma {cop(q.total)} y el movimiento es de {cop(abs(line.amount))}.")
    loan = q.loan
    if loan.kind != "rent" and loan.paid_principal + q.principal > loan.principal:
        raise Conflict("loan_exceeded", "Esta cuota paga más capital del que se debe.")
    consume(line, q.total, "installment")
    main = "admin_services" if loan.kind == "rent" else "loans"
    post(
        q.org,
        line.date,
        f"{q}",
        [
            Dr(main, q.principal, party=loan.lender),
            Dr("interest_expense", q.interest, party=loan.lender),
            Dr("admin_services", q.insurance + q.other, party=loan.lender),
            Cr(line.bank_account.ledger_account, q.total),
        ],
        source=q,
    )
    loan.paid_principal += q.principal
    loan.save()
    q.paid, q.bank_line = True, line
    q.save()
    return q


def recognize_impairment(inv: Invoice, amount: Decimal, reason: str, day: date):
    """Accounting impairment of a receivable. Its tax treatment is a separate, professional decision."""
    if amount <= 0 or amount > inv.balance:
        raise DomainError("impairment_exceeds", f"El saldo de la factura es {cop(inv.balance)}.")
    entry = post(
        inv.org,
        day,
        f"Deterioro factura {inv.number}: {reason}",
        [Dr("impairment", amount, party=inv.party), Cr("customers", amount, party=inv.party, project=inv.project)],
        source=inv,
        purpose=f"impairment-{inv.version}",
    )
    inv.settled += amount
    inv.save()
    return entry
