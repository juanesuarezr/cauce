from datetime import date

from core.api import _URLS as URLS
from core.api import (
    BASE,
    RESOURCES,
    ActionNote,
    ExactDecimal,
    Money,
    OrgView,
    Reason,
    Resource,
    check_version,
    command,
    find,
    lock_company,
    query,
    recent_login,
    ref,
    register,
)
from core.errors import Conflict, DomainError
from core.models import audit
from core.permissions import require
from django.db import transaction
from django.urls import path
from rest_framework import serializers
from rest_framework.response import Response

from modules.files.services import has_support

from . import bank, external, services
from .models import (
    Advance,
    BankAccount,
    BankAccountVersion,
    BankLine,
    Bill,
    CashCount,
    Deduction,
    Expense,
    FiscalEvent,
    FxRate,
    Invoice,
    Loan,
    LoanInstallment,
    Party,
    PaymentIntent,
    PurchaseOrder,
    Settlement,
    Statement,
)
from .models import Note as NoteDoc


def draft(*states):
    return lambda obj: obj.status in (states or ("draft",))


register(
    Resource(
        "parties",
        Party,
        "Clientes y proveedores",
        "tercero",
        read="party.read",
        write="party.write",
        order="name",
        section="more",
        fields="name nit is_customer is_supplier is_employee municipality email phone must_invoice must_invoice_reason withholding_agent "
        "activity portal is_public foreign active",
        list_fields="name nit municipality is_customer is_supplier",
        filters="is_customer is_supplier is_employee",
    )
)


def _party_accounts(acc):
    acc.status = "pending"


register(
    Resource(
        "party-accounts",
        BankAccountVersion,
        "Cuentas de beneficiarios",
        "cuenta de beneficiario",
        read="payment.read",
        write="bank_account.change",
        fields="party bank kind holder_id status verified_by verification",
        editable_fields="party bank kind account_number holder_id",
        can_edit=lambda a: False,
        before_save=_party_accounts,
        filters="party status",
        extra={"masked": lambda a: a.masked},
        section="money",
        help="Cambiar una cuenta crea una versión nueva que otra persona debe verificar por un canal conocido.",
    )
)
register(
    Resource(
        "bank-accounts",
        BankAccount,
        "Cuentas de la empresa",
        "cuenta bancaria",
        read="bank.read",
        write="org.write",
        fields="name bank kind project active",
        editable_fields="name bank account_number kind project active",
        order="name",
        after_save=bank.ensure_ledger_account,
        extra={"masked": lambda a: a.masked},
        section="money",
    )
)


def _bill_files(b):
    return {"conformity": has_support(b, "conformity"), "document": str(b.document_id or "")}


register(
    Resource(
        "bills",
        Bill,
        "Gastos y facturas recibidas",
        "gasto",
        read="bill.read",
        write="bill.write",
        section="money",
        project_path="project",
        fields="supplier number date due_date description subtotal vat vat_deductible withholding withholding_support total project order "
        "cost_center account support_type support_reason purchase_order no_order_reason accrual status submitted_by reviewed_by review_note "
        "dispute document",
        list_fields="number supplier date total project status due_date",
        editable_fields="supplier number date due_date description subtotal vat vat_deductible withholding withholding_support total project "
        "order cost_center account support_type support_reason purchase_order no_order_reason accrual",
        filters="supplier project order status due_date",
        can_edit=draft("draft", "returned"),
        order="-date",
        extra={"balance": lambda b: f"{b.balance:.2f}", "support": _bill_files},
    )
)


def _note_guard(n):
    if bool(n.invoice_id) == bool(n.bill_id):
        raise DomainError("note_target", "Elige una factura de venta o un gasto, no ambos.")


register(
    Resource(
        "notes",
        NoteDoc,
        "Notas crédito",
        "nota crédito",
        read="invoice.read",
        write="invoice.write",
        section="money",
        fields="invoice bill number date subtotal vat reason posted",
        editable_fields="invoice bill number date subtotal vat reason",
        filters="invoice bill",
        can_edit=lambda n: not n.posted,
        before_save=_note_guard,
    )
)


def _collection(i):
    if not i.posted:
        return "none"
    if not i.balance:
        return "paid"
    return "partial" if i.settled else "open"


def _invoice_extra(i):
    return {
        "collection": _collection(i),
        "balance": f"{i.balance:.2f}",
        "expected_cash": f"{i.expected_cash if i.posted else i.total - i.planned_deductions:.2f}",
        "lines": [
            {
                "description": x.description,
                "quantity": format(x.quantity.normalize(), "f"),
                "unit_price": f"{x.unit_price:.2f}",
                "amount": f"{x.amount:.2f}",
                "vat_rate": format(x.vat_rate.normalize(), "f"),
                "vat": f"{x.vat:.2f}",
            }
            for x in i.lines.order_by("id")
        ],
        "deductions": [
            {
                "id": str(d.pk),
                "kind": d.kind,
                "label": d.get_kind_display(),
                "amount": f"{d.amount:.2f}",
                "support": d.support,
                "applied": d.applied,
                "released": f"{d.released:.2f}",
            }
            for d in i.deductions.order_by("created_at")
        ],
        "events": [
            {"kind": e.get_kind_display(), "date": str(e.date), "reference": e.reference, "note": e.note}
            for e in i.events.order_by("created_at")
        ],
    }


register(
    Resource(
        "invoices",
        Invoice,
        "Facturas de venta",
        "factura de venta",
        read="invoice.read",
        write="invoice.write",
        section="money",
        project_path="project",
        order="-date",
        fields="party project claim order number date due_date operation_date municipality payment_method subtotal vat total vat_basis prep_status "
        "fiscal_status cufe delivered_at filing_status filing_number filed_at posted dispute promise_date next_action",
        list_fields="number party date due_date total filing_status fiscal_status",
        editable_fields="party project date due_date operation_date municipality payment_method vat_basis",
        filters="party project claim order posted prep_status fiscal_status filing_status municipality due_date settled",
        can_edit=lambda i: i.prep_status in ("draft", "ready"),
        extra={"detail": _invoice_extra},
    )
)
register(
    Resource(
        "deductions",
        Deduction,
        "Descuentos en el pago",
        "descuento",
        read="invoice.read",
        write="invoice.write",
        section="money",
        fields="invoice kind amount base support municipality advance applied release_date release_condition released certificate",
        editable_fields="invoice kind amount base support municipality advance release_date release_condition",
        filters="invoice kind applied",
        can_edit=lambda d: not d.applied,
        before_save=services.check_deduction,
    )
)
register(
    Resource(
        "advances",
        Advance,
        "Anticipos y avances",
        "anticipo",
        read="bank.read",
        write="invoice.write",
        section="money",
        fields="party project nature basis date amount applied bank_account legalize_by posted",
        editable_fields="party project nature basis date amount bank_account legalize_by",
        filters="party project nature posted",
        can_edit=lambda a: not a.posted,
        extra={"balance": lambda a: f"{a.balance:.2f}"},
    )
)
register(
    Resource(
        "purchase-orders",
        PurchaseOrder,
        "Órdenes de compra",
        "orden de compra",
        read="bill.read",
        write="bill.write",
        section="money",
        project_path="project",
        fields="number supplier project order description amount expected_date status",
        filters="supplier project order status",
    )
)
register(
    Resource(
        "statements",
        Statement,
        "Extractos",
        "extracto",
        read="bank.read",
        fields="bank_account start end opening closing",
        section="money",
    )
)
register(
    Resource(
        "bank-lines",
        BankLine,
        "Movimientos del banco",
        "movimiento",
        read="bank.read",
        order="-date",
        section="money",
        fields="bank_account statement date description reference amount applied status classification",
        list_fields="description date bank_account amount status",
        filters="bank_account status classification",
        extra={"remaining": lambda x: f"{x.remaining:.2f}"},
    )
)


def _settlement_lines(s):
    return [
        {
            "kind": x.kind,
            "amount": f"{x.amount:.2f}",
            "invoice": str(x.invoice or ""),
            "bill": str(x.bill or ""),
            "bank_line": str(x.bank_line_id or ""),
            "support": x.deduction.support if x.deduction else "",
        }
        for x in s.lines.select_related("invoice__party", "bill__supplier", "deduction")
    ]


register(
    Resource(
        "settlements",
        Settlement,
        "Recaudos y pagos aplicados",
        "recibo",
        read="bank.read",
        order="-date",
        section="money",
        fields="number date direction status party reason",
        filters="direction status party lines",
        extra={"lines": _settlement_lines},
    )
)


def _payment_extra(p):
    return {
        "lines": [
            {
                "bill": str(x.bill_id),
                "label": str(x.bill),
                "amount": f"{x.amount:.2f}",
                "balance_after": f"{x.bill.balance - x.amount:.2f}",
            }
            for x in p.lines.select_related("bill__supplier")
        ],
        "alerts": services.payment_alerts(p),
        "needed": services.approvals_needed(p),
        "approvals": [
            {"user": str(a.user), "at": a.at.isoformat(), "valid": a.valid}
            for a in p.approvals.select_related("user").order_by("at")
        ],
        "attempts": [
            {"id": str(a.pk), "status": a.status, "label": a.get_status_display(), "key": a.external_key}
            for a in external.attempts_of(p)
        ],
        "beneficiary_status": p.beneficiary.status,
    }


register(
    Resource(
        "payments",
        PaymentIntent,
        "Pagos",
        "pago",
        read="payment.read",
        section="money",
        fields="number party beneficiary bank_account amount currency concept due_date status prepared_by receipt executed_at",
        list_fields="number party amount concept due_date status",
        filters="party status bank_account",
        extra={"detail": _payment_extra},
    )
)
register(
    Resource(
        "expenses",
        Expense,
        "Gastos de viaje, caja y tarjeta",
        "gasto menor",
        read="expense.read",
        write="expense.write",
        section="money",
        project_path="project",
        fields="kind person date amount description project order cost_center advance bank_account is_personal reimbursable status",
        editable_fields="kind person date amount description project order cost_center advance bank_account is_personal reimbursable",
        filters="kind person project status advance",
        can_edit=draft("draft", "rejected"),
    )
)


def _count(c):
    from modules.ledger.services import balance

    c.expected = balance(c.org, "petty_cash", c.date)
    if c.difference and not c.explanation:
        raise DomainError(
            "difference",
            "El dinero contado no coincide con los libros.",
            fields={"explanation": "Explica la diferencia."},
        )


register(
    Resource(
        "cash-counts",
        CashCount,
        "Arqueos de caja",
        "arqueo",
        read="expense.read",
        write="expense.write",
        section="money",
        fields="date counted receipts expected explanation",
        editable_fields="date counted receipts explanation",
        before_save=_count,
        can_edit=lambda c: False,
        extra={"difference": lambda c: f"{c.difference:.2f}"},
    )
)
register(
    Resource(
        "loans",
        Loan,
        "Préstamos y arrendamientos",
        "préstamo",
        read="bank.read",
        write="ledger.write",
        section="money",
        fields="lender kind reference principal date paid_principal",
        editable_fields="lender kind reference principal date",
        can_edit=lambda x: not x.paid_principal,
    )
)
register(
    Resource(
        "installments",
        LoanInstallment,
        "Cuotas",
        "cuota",
        read="bank.read",
        write="ledger.write",
        order="due_date",
        section="money",
        fields="loan due_date principal interest insurance other paid bank_line",
        editable_fields="loan due_date principal interest insurance other",
        filters="loan paid",
        can_edit=lambda q: not q.paid,
        extra={"total": lambda q: f"{q.total:.2f}"},
    )
)
register(
    Resource(
        "fx-rates",
        FxRate,
        "Tasas de cambio",
        "tasa de cambio",
        read="report.read",
        write="ledger.write",
        section="books",
        fields="currency date rate source",
    )
)


# --- Bills ---------------------------------------------------------------------------------------------------------
@command("bills/<uuid:pk>/submit", cap="bill.write", on="bills", summary="Enviar a revisión")
def bill_submit(ctx, bill, data):
    return services.submit_bill(bill)


@command(
    "bills/<uuid:pk>/post",
    cap="bill.post",
    body=ActionNote,
    on="bills",
    summary="Aprobar el gasto",
)
def bill_post(ctx, bill, data):
    return services.post_bill(bill, data.get("reason", ""))


@command("bills/<uuid:pk>/return", cap="bill.post", body=Reason, on="bills", summary="Devolver para corregir")
def bill_return(ctx, bill, data):
    return services.return_bill(bill, data["reason"])


class CorrectIn(Reason):
    date = serializers.DateField(required=False)


@command("bills/<uuid:pk>/reverse", cap="ledger.reverse", body=CorrectIn, on="bills", summary="Corregir con reverso")
def bill_reverse(ctx, bill, data):
    return services.reverse_bill(bill, data["reason"], data.get("date") or date.today())


class EventIn(serializers.Serializer):
    kind = serializers.ChoiceField(["receipt_ack", "goods_ack", "claim", "accepted"])
    date = serializers.DateField()
    reference = serializers.CharField(max_length=160)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


@command(
    "bills/<uuid:pk>/event",
    cap="bill.write",
    body=EventIn,
    on="bills",
    summary="Registrar acuse, recibo o reclamo hecho en el canal oficial",
)
def bill_event(ctx, bill, data):
    FiscalEvent.objects.create(org=ctx.org, bill=bill, **data)
    if data["kind"] == "claim":
        bill.dispute = data.get("note") or data["reference"]
        bill.save()
    return bill


class WithholdIn(serializers.Serializer):
    rule = serializers.ChoiceField(["tax.withholding_services"])


@command(
    "bills/<uuid:pk>/withholding",
    cap="tax.write",
    body=WithholdIn,
    on="bills",
    summary="Calcular la retención con una regla vigente",
)
def bill_withholding(ctx, bill, data):
    from modules.compliance.engine import apply

    if bill.status not in ("draft", "returned", "review"):
        raise Conflict("locked_record", "Este gasto ya se contabilizó.")
    value, rule = apply(ctx.org, data["rule"], bill.date, {"base": bill.subtotal}, context=f"bill {bill.pk}")
    bill.withholding, bill.withholding_support = value, f"Regla {rule.title}, versión {rule.number}"
    bill.save()
    return bill


# --- Invoices ------------------------------------------------------------------------------------------------------
class InvoiceLineIn(serializers.Serializer):
    description = serializers.CharField(max_length=300)
    quantity = ExactDecimal(max_digits=18, decimal_places=6)
    unit_price = Money()
    vat_rate = ExactDecimal(max_digits=9, decimal_places=4, default=0)


class LinesIn(serializers.Serializer):
    lines = InvoiceLineIn(many=True)


@command("invoices/<uuid:pk>/lines", cap="invoice.write", body=LinesIn, on="invoices", summary="Definir los conceptos")
def invoice_lines(ctx, inv, data):
    if inv.claim_id or inv.lab_charges.exists():
        raise Conflict("linked_lines", "Los conceptos vienen del acta o de la orden. Cámbialos allá.")
    return services.set_lines(inv, data["lines"])


class VatIn(serializers.Serializer):
    vat = Money(required=False)
    rule = serializers.ChoiceField(["tax.vat_services"], required=False)
    vat_basis = serializers.CharField(max_length=300)


@command("invoices/<uuid:pk>/vat", cap="tax.write", body=VatIn, on="invoices", summary="Definir el IVA con su sustento")
def invoice_vat(ctx, inv, data):
    if inv.prep_status not in ("draft", "ready"):
        raise Conflict("invoice_issued", "Esta factura ya se emitió. Corrígela con una nota.")
    value, basis = data.get("vat"), data["vat_basis"]
    if data.get("rule"):
        from modules.compliance.engine import apply

        value, rule = apply(
            ctx.org, data["rule"], inv.operation_date or inv.date, {"base": inv.subtotal}, context=f"invoice {inv.pk}"
        )
        basis = f"{basis} (regla {rule.number})"
    if value is None:
        raise DomainError("vat_required", "Escribe el IVA o elige una regla.", fields={"vat": "Completa el valor."})
    inv.vat, inv.total, inv.vat_basis = value, inv.subtotal + value, basis
    inv.save()
    return inv


@command(
    "invoices/<uuid:pk>/prepare", cap="invoice.write", on="invoices", summary="Revisar que la factura esté completa"
)
def invoice_prepare(ctx, inv, data):
    return services.prepare_invoice(inv)


class IssuedIn(serializers.Serializer):
    number = serializers.CharField(max_length=40)
    cufe = serializers.CharField(max_length=120, required=False, allow_blank=True)
    date = serializers.DateField()


@command(
    "invoices/<uuid:pk>/register-issued",
    cap="invoice.post",
    body=IssuedIn,
    on="invoices",
    summary="Registrar una factura emitida en otra herramienta",
)
def invoice_issued(ctx, inv, data):
    if not has_support(inv) and not ctx.org.practice:
        raise DomainError(
            "support_missing", "Adjunta el XML o PDF oficial.", fields={"support": "Sube la factura emitida."}
        )
    return services.register_issued(inv, data["number"], data.get("cufe", ""), "external", data["date"])


@command("invoices/<uuid:pk>/discard", cap="invoice.write", body=Reason, on="invoices", summary="Descartar un borrador")
def invoice_discard(ctx, inv, data):
    from modules.lab.services import discard_invoice

    return discard_invoice(inv)


class MilestoneIn(serializers.Serializer):
    kind = serializers.ChoiceField(
        ["delivered", "filed", "returned", "accepted", "contingency", "assignment", "contact", "reminder"]
    )
    date = serializers.DateField()
    reference = serializers.CharField(max_length=160, required=False, allow_blank=True)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)
    promise_date = serializers.DateField(required=False, allow_null=True)
    dispute = serializers.CharField(max_length=300, required=False, allow_blank=True)


@command(
    "invoices/<uuid:pk>/event",
    cap="invoice.write",
    body=MilestoneIn,
    on="invoices",
    summary="Registrar entrega, radicación, devolución o gestión",
)
def invoice_event(ctx, inv, data):
    kind = data["kind"]
    if kind in ("delivered", "filed", "returned", "accepted") and inv.prep_status != "issued":
        raise Conflict("not_issued", "La factura todavía no se ha emitido.")
    if kind == "filed" and not data.get("reference"):
        raise DomainError(
            "reference_required", "Escribe el número de radicado.", fields={"reference": "Completa el radicado."}
        )
    if kind == "returned" and not data.get("note"):
        raise DomainError("reason_required", "Escribe por qué la devolvieron.", fields={"note": "Completa el motivo."})
    FiscalEvent.objects.create(
        org=ctx.org,
        invoice=inv,
        kind=kind,
        date=data["date"],
        reference=data.get("reference", ""),
        note=data.get("note", ""),
    )
    if kind == "delivered":
        inv.delivered_at = data["date"]
    if kind == "contingency":
        inv.fiscal_status = "contingency"
    if kind in ("filed", "returned", "accepted"):
        inv.filing_status = kind
    if kind == "filed":
        inv.filing_number, inv.filed_at = data["reference"], data["date"]
    if "promise_date" in data:
        inv.promise_date = data["promise_date"]
    if "dispute" in data:
        inv.dispute = data["dispute"]
    if kind in ("contact", "reminder"):
        inv.next_action = data.get("note", "")[:300]
    inv.save()
    return inv


class ImpairIn(Reason):
    amount = Money()
    date = serializers.DateField()


@command(
    "invoices/<uuid:pk>/impair",
    cap="ledger.write",
    body=ImpairIn,
    on="invoices",
    summary="Registrar deterioro con su análisis",
)
def invoice_impair(ctx, inv, data):
    services.recognize_impairment(inv, data["amount"], data["reason"], data["date"])
    return Invoice.objects.get(pk=inv.pk)


@command("notes/<uuid:pk>/post", cap="invoice.post", on="notes", summary="Contabilizar la nota")
def note_post(ctx, note, data):
    return services.post_note(note)


@query("invoices/<uuid:pk>/reminder", cap="invoice.read", summary="Borrador de recordatorio; no se envía")
def reminder(ctx, request, pk):
    from core.money import cop

    inv = find("invoices", ctx, pk)
    transit = (
        BankLine.objects.filter(org=ctx.org, amount__gt=0)
        .exclude(status="matched")
        .filter(amount__in=[inv.balance, inv.expected_cash])
    )
    blocks = [
        m
        for ok, m in [
            (inv.dispute, "Hay una disputa abierta."),
            (inv.promise_date and inv.promise_date >= date.today(), "Hay un acuerdo de pago vigente."),
            (transit.exists(), "Hay una consignación por el mismo valor sin aclarar."),
        ]
        if ok
    ]
    late = (date.today() - inv.due_date).days if inv.due_date else 0
    text = (
        f"Hola, equipo de {inv.party}. La factura {inv.number} del {inv.date:%d/%m/%Y} tiene un saldo de {cop(inv.expected_cash)}"
        + (f" y venció hace {late} días" if late > 0 else "")
        + ". ¿Nos confirman la fecha de pago? Gracias."
    )
    return {
        "to": inv.party.email or "Falta el correo del cliente",
        "channel": "Copia el texto en tu correo",
        "text": text,
        "do_not_send": blocks,
    }


# --- Advances ------------------------------------------------------------------------------------------------------
@command(
    "advances/<uuid:pk>/post", cap="invoice.post", on="advances", summary="Registrar el dinero recibido o entregado"
)
def advance_post(ctx, adv, data):
    return services.post_advance(adv)


class ApplyIn(serializers.Serializer):
    amount = Money()
    invoice = ref(Invoice, False)
    bill = ref(Bill, False)
    support = serializers.CharField(max_length=300, required=False, allow_blank=True)


@command(
    "advances/<uuid:pk>/apply",
    cap="invoice.post",
    body=ApplyIn,
    on="advances",
    summary="Descontar el anticipo de una factura",
)
def advance_apply(ctx, adv, data):
    if not adv.posted:
        raise Conflict("not_posted", "Primero registra el anticipo.")
    if data.get("invoice"):
        return services.apply_customer_advance(adv, data["invoice"], data["amount"], data.get("support") or adv.basis)
    if data.get("bill"):
        return services.apply_supplier_advance(adv, data["bill"], data["amount"])
    raise DomainError("target_required", "Elige la factura donde se descuenta.")


class ReturnIn(serializers.Serializer):
    bank_line = ref(BankLine)
    amount = Money()


@command(
    "advances/<uuid:pk>/return",
    cap="bank.match",
    body=ReturnIn,
    on="advances",
    summary="Registrar la devolución de un avance",
)
def advance_return(ctx, adv, data):
    return services.return_advance(adv, data["bank_line"], data["amount"])


@command(
    "deductions/<uuid:pk>/release",
    cap="bank.match",
    body=ReturnIn,
    on="deductions",
    summary="Registrar la devolución de una garantía",
)
def guarantee_release(ctx, d, data):
    return services.release_guarantee(d, data["bank_line"], data["amount"])


@command(
    "deductions/<uuid:pk>/certificate", cap="tax.write", on="deductions", summary="Marcar el certificado como recibido"
)
def certificate(ctx, d, data):
    if not has_support(d):
        raise DomainError("support_missing", "Adjunta el certificado.", fields={"support": "Sube el certificado."})
    d.certificate = True
    d.save()
    return d


# --- Bank ----------------------------------------------------------------------------------------------------------
class AllocationIn(serializers.Serializer):
    kind = serializers.ChoiceField(["cash"] + [k for k, _ in Deduction.KINDS])
    amount = Money(min_value=0)
    source_id = serializers.UUIDField()


class MatchIn(serializers.Serializer):
    invoice_id = ref(Invoice)
    version = serializers.IntegerField()
    currency = serializers.CharField(default="COP")
    bank_line_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    allocations = AllocationIn(many=True, required=False)


def _match(ctx, data):
    inv = data["invoice_id"]
    if inv.version != data["version"]:
        raise Conflict("version_conflict", "La factura cambió desde que la abriste.", current_version=inv.version)
    if data["currency"] != inv.currency:
        raise DomainError("currency", "La moneda del abono y de la factura son distintas.")
    allocations = data.get("allocations")
    if not allocations:
        ids = data.get("bank_line_ids") or []
        lines = [find("bank-lines", ctx, i) for i in ids]
        if not lines:
            raise DomainError("bank_line_required", "Elige el movimiento del banco.")
        allocations, room = [], inv.expected_cash
        for x in lines:
            take = min(x.remaining, room)
            if take > 0:
                allocations.append({"kind": "cash", "amount": take, "source_id": x.pk})
                room -= take
        allocations += services.default_allocations(inv, lines[0])[1:]
    return inv, allocations


@command(
    "bank/matches/preview", cap="bank.match", body=MatchIn, summary="Calcular el cruce sin guardar", financial=False
)
def match_preview(ctx, _, data):
    inv, allocations = _match(ctx, data)
    return {
        **services.settlement_preview(inv, allocations),
        "allocations": allocations,
        "invoice": {"id": inv.pk, "version": inv.version, "label": str(inv)},
    }


@command("bank/matches/confirm", cap="bank.match", body=MatchIn, summary="Aplicar el abono")
def match_confirm(ctx, _, data):
    inv, allocations = _match(ctx, data)
    return services.settle(inv, allocations)


@query("bank-lines/<uuid:pk>/candidates", cap="bank.match", summary="Cruces posibles con su explicación")
def line_candidates(ctx, request, pk):
    line = find("bank-lines", ctx, pk)
    options = bank.candidates(line)
    sure = bank.unambiguous(options)
    exact = [o for o in options if o["exact"]]
    note = "Elige con qué corresponde." if options else "No encontramos un registro parecido."
    if len(exact) > 1:
        note = f"Hay {len(exact)} opciones por el mismo valor. Elige la correcta; no lo haremos por ti."
    return {
        "line": RESOURCES["bank-lines"].render(line),
        "options": options[:20],
        "suggested": sure and sure["id"],
        "note": note,
        "classes": [
            {"value": k, "label": v[0]} for k, v in bank.CLASSES.items() if not v[2] or (v[2] > 0) == (line.amount > 0)
        ],
    }


class ClassifyIn(serializers.Serializer):
    kind = serializers.ChoiceField(list(bank.CLASSES))
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


@command(
    "bank-lines/<uuid:pk>/classify",
    cap="bank.match",
    body=ClassifyIn,
    on="bank-lines",
    summary="Explicar un movimiento sin factura",
)
def line_classify(ctx, line, data):
    bank.classify(line, data["kind"], data.get("note", ""))
    return line


class PairIn(serializers.Serializer):
    other = ref(BankLine)


@command(
    "bank-lines/<uuid:pk>/transfer",
    cap="bank.match",
    body=PairIn,
    on="bank-lines",
    summary="Unir las dos partes de un traslado propio",
)
def line_transfer(ctx, line, data):
    bank.transfer(line, data["other"])
    return BankLine.objects.get(pk=line.pk)


class LinkIn(serializers.Serializer):
    payment = ref(PaymentIntent, False)
    installment = ref(LoanInstallment, False)
    loan = ref(Loan, False)
    bills = serializers.ListField(child=serializers.DictField(), required=False)


@command(
    "bank-lines/<uuid:pk>/link",
    cap="bank.match",
    body=LinkIn,
    on="bank-lines",
    summary="Cruzar con un pago, cuota, crédito o facturas ya pagadas",
)
def line_link(ctx, line, data):
    if data.get("payment"):
        return services.reconcile_payment(data["payment"], line)
    if data.get("installment"):
        return services.pay_installment(data["installment"], line)
    if data.get("loan"):
        services.post_loan(data["loan"], line)
        return line
    from decimal import Decimal

    rows = [
        {"bill": find("bills", ctx, x["bill"]), "amount": Decimal(str(x["amount"]))} for x in data.get("bills") or []
    ]
    return services.pay_from_statement(line, rows)


@command(
    "bank-lines/<uuid:pk>/undo",
    cap="bank.match",
    body=Reason,
    on="bank-lines",
    summary="Deshacer el cruce sin tocar el extracto",
)
def line_undo(ctx, line, data):
    return bank.undo_line(line, data["reason"])


@query("bank/reconciliation", cap="bank.read", summary="Libros frente a extracto por cuenta", params=("until",))
def reconciliation(ctx, request):
    until = date.fromisoformat(request.query_params.get("until") or date.today().isoformat())
    return {
        "results": [
            bank.reconciliation(b, until) for b in BankAccount.objects.filter(org=ctx.org, active=True).order_by("name")
        ]
    }


# --- Payments ------------------------------------------------------------------------------------------------------
class PayBillIn(serializers.Serializer):
    bill = ref(Bill)
    amount = Money()


class PaymentIn(serializers.Serializer):
    bills = PayBillIn(many=True)
    bank_account = ref(BankAccount)
    beneficiary = ref(BankAccountVersion)
    concept = serializers.CharField(max_length=200)
    due_date = serializers.DateField(required=False, allow_null=True)


@command("payments/prepare", cap="payment.prepare", body=PaymentIn, summary="Preparar un pago; no mueve dinero")
def payment_prepare(ctx, _, data):
    return services.prepare_payment(ctx.org, **data)


class BatchIn(serializers.Serializer):
    bills = PayBillIn(many=True)
    bank_account = ref(BankAccount)


@command(
    "payments/prepare-batch",
    cap="payment.prepare",
    body=BatchIn,
    summary="Un pago por proveedor con su cuenta verificada",
)
def payment_batch(ctx, _, data):
    groups = {}
    for x in data["bills"]:
        groups.setdefault(x["bill"].supplier_id, []).append(x)
    out = []
    for supplier, bills in groups.items():
        account = BankAccountVersion.objects.filter(party=supplier, status="verified").first()
        if account is None:
            raise DomainError(
                "account_missing",
                f"{bills[0]['bill'].supplier} no tiene una cuenta verificada.",
                next_action="Tesorería la registra en Dinero y gerencia la verifica.",
            )
        numbers = ", ".join(x["bill"].number for x in bills)
        out.append(
            services.prepare_payment(
                ctx.org,
                bills=bills,
                bank_account=data["bank_account"],
                beneficiary=account,
                concept=f"Facturas {numbers}"[:200],
            )
        )
    return {"results": [{"id": p.pk, "label": str(p), "amount": p.amount} for p in out]}


class ChangeIn(Reason):
    beneficiary = ref(BankAccountVersion, False)
    amount = Money(required=False)
    concept = serializers.CharField(max_length=200, required=False)
    bank_account = ref(BankAccount, False)


@command(
    "payments/<uuid:pk>/change",
    cap="payment.prepare",
    body=ChangeIn,
    on="payments",
    summary="Cambiar un pago; anula las aprobaciones",
)
def payment_change(ctx, p, data):
    return services.change_payment(p, **data)


@command(
    "payment-intents/<uuid:pk>/approve",
    risky=True,
    cap="payment.approve",
    on="payments",
    summary="Aprobar el pago tal como está",
)
def payment_approve(ctx, p, data):
    return services.approve_payment(p)


class SentIn(serializers.Serializer):
    channel = serializers.CharField(max_length=80)


@command(
    "payments/<uuid:pk>/mark-sent",
    cap="payment.execute",
    body=SentIn,
    on="payments",
    summary="Registrar que se envió por el banco",
)
def payment_sent(ctx, p, data):
    return services.mark_sent(p)


class PaidIn(serializers.Serializer):
    date = serializers.DateField()
    receipt = serializers.CharField(max_length=160)


@command(
    "payments/<uuid:pk>/confirm",
    cap="payment.execute",
    body=PaidIn,
    on="payments",
    summary="Registrar el comprobante bancario",
)
def payment_confirm(ctx, p, data):
    return services.confirm_payment(p, data["date"], data["receipt"])


class BackIn(Reason):
    date = serializers.DateField()


@command(
    "payments/<uuid:pk>/returned",
    cap="payment.execute",
    body=BackIn,
    on="payments",
    summary="Registrar un pago devuelto",
)
def payment_back(ctx, p, data):
    return services.payment_returned(p, data["date"], data["reason"])


@command(
    "payments/<uuid:pk>/cancel", cap="payment.prepare", body=Reason, on="payments", summary="Cancelar antes de enviar"
)
def payment_cancel(ctx, p, data):
    if p.status not in ("prepared", "approved"):
        raise Conflict("payment_sent", "Este pago ya se envió y no se puede cancelar.")
    p.status = "cancelled"
    p.save()
    return p


@command(
    "party-accounts/<uuid:pk>/verify",
    risky=True,
    cap="payment.approve",
    body=Reason,
    on="party-accounts",
    summary="Confirmar la cuenta por un canal conocido",
)
def account_verify(ctx, acc, data):
    return services.verify_account(acc, data["reason"])


class ScenarioIn(serializers.Serializer):
    scenario = serializers.ChoiceField(["ok", "timeout", "reject"], default="ok")


class Execute(OrgView):
    """Outside the generic command: the provider call must not hold a database transaction."""

    resource, cap, begin = "", "", None

    def post(self, request, org_id, pk):
        require(self.ctx.membership, self.cap)
        recent_login(request, self.ctx.org)
        data = ScenarioIn(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            lock_company(self.ctx.org)
            obj = find(self.resource, self.ctx, pk)
            check_version(request, obj)
            attempt = type(self).begin(obj)
            audit(f"{self.resource}.send", obj, attempt=attempt.external_key)
        result = external.call(attempt, dict(data.validated_data))
        return Response(RESOURCES[self.resource].render(type(result).objects.get(pk=result.pk)))


class ExecutePayment(Execute):
    resource, cap, begin = "payments", "payment.execute", staticmethod(external.begin_payment)


class SubmitInvoice(Execute):
    resource, cap, begin = "invoices", "invoice.post", staticmethod(external.begin_invoice)


class ExternalStatus(OrgView):
    def post(self, request, org_id, pk, resource):
        require(self.ctx.membership, RESOURCES[resource].read)
        obj = find(resource, self.ctx, pk)
        attempt = external.attempts_of(obj).last()
        if attempt is None:
            raise Conflict("nothing_sent", "No hay una solicitud enviada.")
        result = external.check_status(attempt)
        return Response(RESOURCES[resource].render(type(result).objects.get(pk=result.pk)))


class NoticeIn(serializers.Serializer):
    external_id = serializers.CharField(max_length=120)
    key = serializers.CharField(max_length=80)


@command(
    "external/simulator/notice",
    cap="payment.execute",
    body=NoticeIn,
    summary="Notificación del simulador de práctica",
    financial=False,
)
def notice(ctx, _, data):
    external.channel(ctx.org)
    return external.notification(ctx.org, "simulator", data["external_id"], data["key"])


URLS += [
    path(f"{BASE}payment-intents/<uuid:pk>/execute", ExecutePayment.as_view()),
    path(f"{BASE}invoices/<uuid:pk>/submit", SubmitInvoice.as_view()),
    path(f"{BASE}payments/<uuid:pk>/external-status", ExternalStatus.as_view(), {"resource": "payments"}),
    path(f"{BASE}invoices/<uuid:pk>/external-status", ExternalStatus.as_view(), {"resource": "invoices"}),
]


# --- Expenses ------------------------------------------------------------------------------------------------------
@command("expenses/<uuid:pk>/submit", cap="expense.write", on="expenses", summary="Enviar el gasto a aprobación")
def expense_submit(ctx, e, data):
    return services.submit_expense(e)


@command("expenses/<uuid:pk>/approve", cap="expense.approve", on="expenses", summary="Aprobar y contabilizar")
def expense_approve(ctx, e, data):
    out = services.approve_expense(e)
    if e.order:
        from modules.lab.services import add_cost

        add_cost(e.order, "field", str(e), e.amount, e, e.date)
    return out


@command("expenses/<uuid:pk>/reject", cap="expense.approve", body=Reason, on="expenses", summary="Rechazar con motivo")
def expense_reject(ctx, e, data):
    if e.status != "review":
        raise Conflict("not_in_review", "Este gasto no está por aprobar.")
    e.status = "rejected"
    e.save()
    return e


class FundIn(serializers.Serializer):
    bank_account = ref(BankAccount)
    amount = Money()
    date = serializers.DateField()


@command("petty-cash/fund", cap="payment.execute", body=FundIn, summary="Reponer caja menor")
def fund(ctx, _, data):
    return services.fund_petty_cash(ctx.org, data["bank_account"], data["amount"], data["date"])
