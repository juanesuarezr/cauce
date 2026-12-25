import hashlib
import json
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import emit
from core.models import audit, next_number
from core.money import ZERO, money
from django.db.models import Sum

from .models import Account, Accrual, ClosingSnapshot, JournalEntry, JournalLine, Period

RULES_VERSION = "contable-1"

# Teaching chart: (code, name, kind, semantic). Companies edit it or import their own.
CHART = [
    ("1105", "Caja menor", "asset", "petty_cash"),
    ("1110", "Bancos", "asset", "bank"),
    ("1130", "Dinero en tránsito entre bancos", "asset", "bank_transit"),
    ("1305", "Clientes", "asset", "customers"),
    ("1330", "Anticipos a proveedores y empleados", "asset", "advances_paid"),
    ("1345", "Ingresos por facturar", "asset", "unbilled"),
    ("1355", "Retenciones a favor", "asset", "withholdings_receivable"),
    ("1360", "Garantías retenidas por clientes", "asset", "guarantees"),
    ("1365", "Cuentas por cobrar a empleados", "asset", "employee_receivable"),
    ("1380", "Recobros de incapacidades", "asset", "sick_leave_receivable"),
    ("1435", "Insumos e inventario", "asset", "inventory"),
    ("1520", "Equipos", "asset", "equipment"),
    ("1592", "Depreciación acumulada", "asset", "accumulated_depreciation"),
    ("1705", "Gastos pagados por anticipado", "asset", "prepaid"),
    ("2105", "Préstamos y arrendamientos", "liability", "loans"),
    ("2205", "Proveedores", "liability", "suppliers"),
    ("2330", "Costos por recibir factura", "liability", "accruals"),
    ("2365", "Retenciones por pagar", "liability", "withholdings_payable"),
    ("2370", "Aportes de nómina por pagar", "liability", "payroll_contributions"),
    ("2408", "IVA por pagar", "liability", "vat_payable"),
    ("2409", "IVA descontable", "asset", "vat_deductible"),
    ("2412", "Impuestos por pagar", "liability", "taxes_payable"),
    ("2505", "Salarios por pagar", "liability", "salaries_payable"),
    ("2610", "Prestaciones sociales por pagar", "liability", "benefits_payable"),
    ("2805", "Anticipos recibidos de clientes", "liability", "customer_advances"),
    ("2810", "Consignaciones por identificar", "liability", "unidentified_deposits"),
    ("2815", "Dividendos por pagar", "liability", "dividends_payable"),
    ("3105", "Capital", "equity", "capital"),
    ("3305", "Reservas", "equity", "reserves"),
    ("3705", "Resultados de años anteriores", "equity", "retained_earnings"),
    ("3999", "Saldos de apertura", "equity", "opening"),
    ("4155", "Ingresos por servicios", "income", "revenue"),
    ("4210", "Rendimientos financieros", "income", "interest_income"),
    ("4295", "Otros ingresos", "income", "other_income"),
    ("5105", "Gastos de personal", "expense", "admin_payroll"),
    ("5135", "Servicios y gastos de oficina", "expense", "admin_services"),
    ("5160", "Depreciación", "expense", "depreciation"),
    ("5199", "Deterioro de cartera", "expense", "impairment"),
    ("5305", "Comisiones y gastos bancarios", "expense", "bank_fees"),
    ("5310", "Intereses", "expense", "interest_expense"),
    ("5405", "Impuesto de renta", "expense", "income_tax"),
    ("5895", "Diferencia en cambio", "expense", "fx_difference"),
    ("6105", "Personal de proyectos", "cost", "project_payroll"),
    ("6135", "Servicios de terceros", "cost", "subcontract"),
    ("6140", "Viajes y transporte", "cost", "travel"),
    ("6145", "Insumos consumidos", "cost", "supplies"),
    ("6150", "Trabajo interno de laboratorio", "cost", "internal_lab"),
    ("6155", "Trabajo de laboratorio trasladado", "cost", "internal_lab_transfer"),
    ("6190", "Bajas y diferencias de inventario", "cost", "stock_loss"),
]
DEBIT_KINDS = {"asset", "expense", "cost"}


@dataclass
class Line:
    account: str | Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    party: Any = None
    project: Any = None
    cost_center: Any = None
    order: Any = None
    memo: str = ""


def Dr(account, amount, **dims):  # noqa: N802
    return Line(account, debit=money(amount), **dims)


def Cr(account, amount, **dims):  # noqa: N802
    return Line(account, credit=money(amount), **dims)


def install_chart(org):
    for code, name, kind, semantic in CHART:
        Account.objects.get_or_create(org=org, code=code, defaults={"name": name, "kind": kind, "semantic": semantic})


def account(org, semantic) -> Account:
    found = Account.objects.filter(org=org, semantic=semantic, active=True).first()
    if found is None:
        label = next((n for _, n, _, s in CHART if s == semantic), semantic)
        raise DomainError(
            "account_missing",
            f"Falta indicar qué cuenta usa tu empresa para «{label}».",
            next_action="Ve a Más › Libros › Plan de cuentas y asigna la cuenta.",
        )
    return found


def period_for(org, day: date) -> Period:
    return Period.objects.get_or_create(org=org, year=day.year, month=day.month)[0]


def require_open(org, day: date) -> Period:
    period = period_for(org, day)
    if period.status == "closed":
        raise Conflict(
            "period_closed",
            "El mes ya está cerrado. Puedes pedir una corrección y conservar el registro original.",
            next_action="Solicitar corrección",
            period={"id": str(period.pk), "label": str(period)},
        )
    return period


def post(org, day: date, memo: str, lines: list[Line], *, source=None, purpose="post", reversal_of=None):
    """The only way into the books. Balanced, open period, active accounts, one entry per effect."""
    lines = [line for line in lines if line.debit or line.credit]
    if source is not None:
        seen = JournalEntry.objects.filter(
            org=org, source_model=source._meta.label_lower, source_id=source.pk, purpose=purpose
        ).first()
        if seen:
            return seen
    if len(lines) < 2:
        raise DomainError("empty_entry", "Un asiento necesita al menos dos movimientos con valor.")
    if any(x.debit < 0 or x.credit < 0 for x in lines) or any(x.debit and x.credit for x in lines):
        raise DomainError("bad_line", "Cada línea lleva un solo valor positivo, al debe o al haber.")
    debit, credit = sum((x.debit for x in lines), ZERO), sum((x.credit for x in lines), ZERO)
    if debit != credit:
        raise DomainError("unbalanced_entry", f"El asiento no cuadra: débitos {debit} y créditos {credit}.")
    period = require_open(org, day)
    entry = JournalEntry.objects.create(
        org=org,
        number=next_number(org, "journal", "CO-"),
        date=day,
        memo=memo[:300],
        period=period,
        source_model=source._meta.label_lower if source is not None else "",
        source_id=source.pk if source is not None else None,
        purpose=purpose,
        rule_version=RULES_VERSION,
        approved_by=current().user,
        reversal_of=reversal_of,
    )
    rows = []
    for x in lines:
        acc = x.account if isinstance(x.account, Account) else account(org, x.account)
        for thing in (acc, x.party, x.project, x.cost_center, x.order):
            if thing is not None and thing.org_id != org.pk:
                raise Conflict("cross_company", "El asiento mezcla registros de empresas distintas.")
        if not acc.active:
            raise DomainError("inactive_account", f"La cuenta {acc} está inactiva.")
        if (acc.requires_project and not x.project) or (acc.requires_party and not x.party):
            raise DomainError("missing_dimension", f"La cuenta {acc} exige indicar proyecto o tercero.")
        rows.append(
            JournalLine(
                org=org,
                entry=entry,
                date=day,
                account=acc,
                debit=x.debit,
                credit=x.credit,
                party=x.party,
                project=x.project,
                order=x.order,
                memo=x.memo[:200],
                cost_center=x.cost_center or getattr(x.project, "cost_center", None),
            )
        )
    JournalLine.objects.bulk_create(rows)
    return entry


def reverse(entry: JournalEntry, day: date, reason: str):
    if JournalEntry.objects.filter(reversal_of=entry).exists():
        raise Conflict("already_reversed", "Este asiento ya fue reversado.")
    if entry.reversal_of_id:
        raise Conflict("is_reversal", "Un reverso no se reversa. Registra el asiento correcto.")
    lines = [
        Line(x.account, x.credit, x.debit, x.party, x.project, x.cost_center, x.order, x.memo)
        for x in entry.lines.select_related("account", "party", "project", "cost_center", "order")
    ]
    out = post(entry.org, day, f"Reverso de {entry.number}: {reason}", lines, purpose="reversal", reversal_of=entry)
    audit("ledger.reverse", entry, reason=reason, reversal=out.number)
    return out


def balance(org, semantic, until=None, since=None, **dims) -> Decimal:
    """Natural-side balance: positive for the side where the account normally grows."""
    qs = JournalLine.objects.filter(org=org, account__semantic=semantic, **dims)
    if until:
        qs = qs.filter(date__lte=until)
    if since:
        qs = qs.filter(date__gte=since)
    total = qs.aggregate(d=Sum("debit"), c=Sum("credit"))
    net = (total["d"] or ZERO) - (total["c"] or ZERO)
    kind = next(k for _, _, k, s in CHART if s == semantic)
    return net if kind in DEBIT_KINDS else -net


def trial_balance(org, until: date, since: date | None = None):
    qs = JournalLine.objects.filter(org=org, date__lte=until)
    if since:
        qs = qs.filter(date__gte=since)
    rows = (
        qs.values("account", "account__code", "account__name", "account__kind")
        .annotate(d=Sum("debit"), c=Sum("credit"))
        .order_by("account__code")
    )
    return [
        {
            "account": str(r["account"]),
            "code": r["account__code"],
            "name": r["account__name"],
            "kind": r["account__kind"],
            "debit": r["d"],
            "credit": r["c"],
            "balance": r["d"] - r["c"],
        }
        for r in rows
    ]


def accrue(accrual: Accrual):
    dims = {"party": accrual.party, "project": accrual.project, "order": accrual.order}
    return post(
        accrual.org,
        accrual.date,
        f"Costo sin factura: {accrual.reason}",
        [Dr("subcontract", accrual.amount, **dims), Cr("accruals", accrual.amount, **dims)],
        source=accrual,
        purpose="accrue",
    )


STEPS = [
    ("documents", "Recoger soportes", "contabilidad"),
    ("banks", "Cuadrar bancos", "tesoreria"),
    ("projects", "Revisar proyectos y órdenes", "direccion_proyecto"),
    ("payroll_taxes", "Revisar nómina e impuestos", "contabilidad"),
    ("adjustments", "Registrar ajustes", "contabilidad"),
    ("reports", "Preparar informes", "contabilidad"),
    ("approve", "Aprobar cierre", "gerencia"),
]


def month_range(period):
    return date(period.year, period.month, 1), date(period.year, period.month, monthrange(period.year, period.month)[1])


def close(period: Period, justification: str):
    from modules.work.detectors import preflight

    if period.status == "closed":
        raise Conflict("already_closed", "Este mes ya está cerrado.")
    start, end = month_range(period)
    if end >= date.today():
        raise DomainError("period_not_over", "El mes todavía no termina. Podrás cerrarlo desde el día siguiente.")
    checks = preflight(period)
    blocking = [c for c in checks if c["level"] == "block" and c["count"]]
    if blocking:
        raise DomainError(
            "close_blocked",
            "Hay diferencias que impiden cerrar: " + "; ".join(c["title"] for c in blocking) + ".",
            next_action="Resuelve los bloqueos de la lista.",
            checks=[c["key"] for c in blocking],
        )
    warnings = [c for c in checks if c["count"]]
    if warnings and not justification:
        raise DomainError(
            "justification_required",
            "Hay pendientes por justificar antes de cerrar.",
            fields={"reason": "Explica por qué se puede cerrar con estos pendientes."},
        )
    data = {
        "trial_balance": trial_balance(period.org, end),
        "month_movement": trial_balance(period.org, end, start),
        "warnings": [{k: c[k] for k in ("key", "title", "count")} for c in warnings],
        "justification": justification,
        "rules": RULES_VERSION,
        "until": end,
    }
    text = json.dumps(data, default=str, sort_keys=True)
    ClosingSnapshot.objects.create(
        period=period,
        number=period.snapshots.count() + 1,
        by=current().user,
        data=json.loads(text),
        digest=hashlib.sha256(text.encode()).hexdigest(),
    )
    period.status = "closed"
    period.save()
    audit("period.close", period, reason=justification)
    emit("period.closed", period)
    return period


def reopen(period: Period, reason: str):
    if period.status != "closed":
        raise Conflict("not_closed", "Este mes está abierto.")
    later = Period.objects.filter(org=period.org, status="closed", year__gte=period.year).exclude(pk=period.pk)
    if any((p.year, p.month) > (period.year, period.month) for p in later):
        raise Conflict(
            "later_closed", "Hay meses posteriores cerrados. Reábrelos primero, del más reciente al más antiguo."
        )
    period.status = "open"
    period.steps = {}
    period.save()
    audit("period.reopen", period, reason=reason)
    emit("period.reopened", period, key=str(period.version))
    return period
