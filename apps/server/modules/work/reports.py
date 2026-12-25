"""Reports computed from the books and the operational records. Every figure names the rows that explain it."""

from datetime import date, timedelta
from decimal import Decimal

from core.errors import DomainError, NotFound
from core.money import ZERO
from django.db.models import F, Sum

from modules.finance.models import BankAccount, Bill, Invoice, LoanInstallment
from modules.lab.models import ServiceOrder
from modules.lab.services import order_costs
from modules.ledger.models import Account, JournalEntry, JournalLine
from modules.ledger.services import DEBIT_KINDS, trial_balance
from modules.payroll.models import PayrollRun
from modules.projects.models import Project
from modules.projects.services import financials

from .detectors import RESOURCE

REPORTS: dict[str, dict] = {}


def report(key, title, explain, cap="report.read", params=()):
    def decorate(fn):
        REPORTS[key] = {"key": key, "title": title, "explain": explain, "cap": cap, "params": list(params), "run": fn}
        return fn

    return decorate


def col(key, label, kind="money", **extra):
    return {"key": key, "label": label, "type": kind, **extra}


NAME = col("label", "Concepto", "text")


def natural(row):
    return row["balance"] if row["kind"] in DEBIT_KINDS else -row["balance"]


def span(p):
    until = p.get("until") or date.today()
    return p.get("since") or date(until.year, 1, 1), until


def _accounts(org, since, until, kinds, **drill):
    return [
        {
            "label": f"{r['code']} · {r['name']}",
            "amount": natural(r),
            "kind": r["kind"],
            "drill": {"account": r["account"], "since": str(since) if since else "", "until": str(until), **drill},
        }
        for r in trial_balance(org, until, since)
        if r["kind"] in kinds and r["balance"]
    ]


def total(rows, field="amount"):
    return sum((r[field] for r in rows if r.get(field) is not None and not r.get("level")), ZERO)


@report(
    "pnl",
    "Resultados",
    "Ingresos menos costos y gastos registrados en los libros en estas fechas.",
    params=("since", "until"),
)
def pnl(org, p):
    since, until = span(p)
    parts = {k: _accounts(org, since, until, [k]) for k in ("income", "cost", "expense")}
    income, cost, expense = (total(parts[k]) for k in ("income", "cost", "expense"))
    rows = [
        *parts["income"],
        {"label": "Total de ingresos", "amount": income, "level": "subtotal"},
        *parts["cost"],
        {"label": "Total de costos de los trabajos", "amount": cost, "level": "subtotal"},
        {"label": "Resultado después de costos", "amount": income - cost, "level": "subtotal"},
        *parts["expense"],
        {"label": "Total de gastos de la empresa", "amount": expense, "level": "subtotal"},
    ]
    return {
        "columns": [NAME, col("amount", "Valor")],
        "rows": rows,
        "total": {"label": "Resultado", "amount": income - cost - expense},
    }


@report("balance_sheet", "Lo que tienes y lo que debes", "Activos, deudas y patrimonio a una fecha.", params=("until",))
def balance_sheet(org, p):
    until = p.get("until") or date.today()
    asset, liability, equity = (_accounts(org, None, until, [k]) for k in ("asset", "liability", "equity"))
    result = sum(
        (
            natural(r) * (1 if r["kind"] == "income" else -1)
            for r in trial_balance(org, until)
            if r["kind"] in ("income", "cost", "expense")
        ),
        ZERO,
    )
    equity.append(
        {
            "label": "Resultado acumulado sin distribuir",
            "amount": result,
            "drill": {"report": "pnl", "since": "2000-01-01", "until": str(until)},
        }
    )
    a, b, c = total(asset), total(liability), total(equity)
    rows = [
        *asset,
        {"label": "Total de activos", "amount": a, "level": "subtotal"},
        *liability,
        {"label": "Total de deudas", "amount": b, "level": "subtotal"},
        *equity,
        {"label": "Total de patrimonio", "amount": c, "level": "subtotal"},
    ]
    return {
        "columns": [NAME, col("amount", "Valor")],
        "rows": rows,
        "total": {"label": "Activos menos deudas y patrimonio (debe ser cero)", "amount": a - b - c},
    }


@report(
    "trial_balance",
    "Balance de prueba",
    "Movimientos y saldo de cada cuenta. Débitos y créditos deben sumar lo mismo.",
    "ledger.read",
    ("since", "until"),
)
def trial(org, p):
    since, until = p.get("since"), p.get("until") or date.today()
    rows = [
        {
            "label": f"{r['code']} · {r['name']}",
            "debit": r["debit"],
            "credit": r["credit"],
            "balance": r["balance"],
            "drill": {"account": r["account"], "since": str(since or ""), "until": str(until)},
        }
        for r in trial_balance(org, until, since)
    ]
    return {
        "columns": [NAME, col("debit", "Débito"), col("credit", "Crédito"), col("balance", "Saldo")],
        "rows": rows,
        "total": {"label": "Total", **{k: total(rows, k) for k in ("debit", "credit", "balance")}},
    }


@report("journal", "Libro diario", "Todos los asientos en orden, con cada línea.", "ledger.read", ("since", "until"))
def journal(org, p):
    since, until = span(p)
    lines = (
        JournalLine.objects.filter(org=org, date__range=(since, until))
        .select_related("entry", "account", "party", "project")
        .order_by("date", "entry__number", "id")
    )
    count = lines.count()
    rows = [
        {
            "date": x.date,
            "number": x.entry.number,
            "label": x.entry.memo,
            "account": str(x.account),
            "party": str(x.party or ""),
            "debit": x.debit,
            "credit": x.credit,
            "drill": {"entry": str(x.entry_id)},
        }
        for x in lines[: p.get("limit") or 1000]
    ]
    t = lines.aggregate(d=Sum("debit"), c=Sum("credit"))
    return {
        "columns": [
            col("date", "Fecha", "date"),
            col("number", "Comprobante", "text"),
            NAME,
            col("account", "Cuenta", "text"),
            col("party", "Tercero", "text"),
            col("debit", "Débito"),
            col("credit", "Crédito"),
        ],
        "rows": rows,
        "count": count,
        "note": f"Se muestran {len(rows)} de {count} líneas. Exporta para verlas todas." if count > len(rows) else "",
        "total": {"label": "Total", "debit": t["d"] or ZERO, "credit": t["c"] or ZERO},
    }


@report(
    "ledger",
    "Movimientos de una cuenta",
    "Cada movimiento y el saldo que va quedando.",
    "ledger.read",
    ("account", "since", "until"),
)
def ledger(org, p):
    since, until = span(p)
    account = Account.objects.filter(org=org, pk=p["account"]).first() if p.get("account") else None
    if account is None:
        raise DomainError("account_required", "Elige una cuenta.", fields={"account": "Elige una cuenta."})
    sign = 1 if account.kind in DEBIT_KINDS else -1
    base = JournalLine.objects.filter(org=org, account=account)
    before = base.filter(date__lt=since).aggregate(d=Sum("debit"), c=Sum("credit"))
    running = sign * ((before["d"] or ZERO) - (before["c"] or ZERO))
    rows = [
        {
            "date": None,
            "number": "",
            "label": "Saldo anterior",
            "debit": None,
            "credit": None,
            "balance": running,
            "level": "subtotal",
        }
    ]
    for x in base.filter(date__range=(since, until)).select_related("entry").order_by("date", "entry__number", "id"):
        running += sign * (x.debit - x.credit)
        rows.append(
            {
                "date": x.date,
                "number": x.entry.number,
                "label": x.entry.memo,
                "debit": x.debit,
                "credit": x.credit,
                "balance": running,
                "drill": {"entry": str(x.entry_id)},
            }
        )
    return {
        "title": f"Movimientos de {account}",
        "columns": [
            col("date", "Fecha", "date"),
            col("number", "Comprobante", "text"),
            NAME,
            col("debit", "Débito"),
            col("credit", "Crédito"),
            col("balance", "Saldo"),
        ],
        "rows": rows,
        "total": {
            "label": "Saldo final",
            "debit": total(rows, "debit"),
            "credit": total(rows, "credit"),
            "balance": running,
        },
    }


BUCKETS = [
    ("current", "Sin vencer", None, 0),
    ("d30", "1 a 30 días", 1, 30),
    ("d60", "31 a 60 días", 31, 60),
    ("d90", "61 a 90 días", 61, 90),
    ("d91", "Más de 90 días", 91, None),
]


def bucket(due, until):
    days = (until - due).days if due else 0
    return next(k for k, _, lo, hi in BUCKETS if (lo is None or days >= lo) and (hi is None or days <= hi))


def _balance_at(doc, until):
    """Balance at a past cutoff: total minus what was applied up to that date."""
    from modules.finance.models import SettlementLine

    if until >= date.today():
        return doc.balance
    f = {"invoice": doc} if isinstance(doc, Invoice) else {"bill": doc}
    paid = (
        SettlementLine.objects.filter(**f, settlement__status="confirmed", settlement__date__lte=until).aggregate(
            s=Sum("amount")
        )["s"]
        or ZERO
    )
    noted = sum((n.total for n in doc.notes.filter(posted=True, date__lte=until)), ZERO)
    return doc.total - getattr(doc, "withholding", ZERO) - paid - noted


def _aging(docs, party_of, until, key):
    parties = {}
    for d in docs:
        value = _balance_at(d, until)
        if value:
            party = party_of(d)
            row = parties.setdefault(
                party.pk,
                {
                    "label": party.name,
                    **{b[0]: ZERO for b in BUCKETS},
                    "amount": ZERO,
                    "drill": {"party": str(party.pk), "until": str(until)},
                },
            )
            row[bucket(d.due_date, until)] += value
            row["amount"] += value
    rows = sorted(parties.values(), key=lambda r: (-r["amount"], r["label"]))
    fields = [b[0] for b in BUCKETS] + ["amount"]
    return {
        "columns": [col("label", key, "text"), *(col(b[0], b[1]) for b in BUCKETS), col("amount", "Total")],
        "rows": rows,
        "total": {"label": "Total", **{f: total(rows, f) for f in fields}},
    }


@report("receivables", "Lo que te deben", "Facturas con saldo, por cliente y días de mora.", "invoice.read", ("until",))
def receivables(org, p):
    until = p.get("until") or date.today()
    return _aging(
        Invoice.objects.filter(org=org, posted=True, date__lte=until).select_related("party"),
        lambda i: i.party,
        until,
        "Cliente",
    )


@report("payables", "Lo que debes", "Gastos con saldo, por proveedor y días de vencidos.", "bill.read", ("until",))
def payables(org, p):
    until = p.get("until") or date.today()
    return _aging(
        Bill.objects.filter(org=org, status="posted", date__lte=until).select_related("supplier"),
        lambda b: b.supplier,
        until,
        "Proveedor",
    )


@report(
    "cash_flow",
    "Entradas y salidas de dinero",
    "Dinero que entró y salió de tus cuentas. Los traslados propios no cuentan.",
    params=("since", "until"),
)
def cash_flow(org, p):
    since, until = span(p)
    rows = {}
    for key, label, amount, _ in _cash_moves(org, since, until):
        r = rows.setdefault(
            key, {"label": label, "amount": ZERO, "drill": {"group": key, "since": str(since), "until": str(until)}}
        )
        r["amount"] += amount
    opening = _cash_at(org, since - timedelta(days=1))
    listed = sorted(rows.values(), key=lambda r: -r["amount"])
    change = total(listed)
    return {
        "columns": [NAME, col("amount", "Valor")],
        "rows": [
            {"label": "Dinero al empezar", "amount": opening, "level": "subtotal"},
            *listed,
            {"label": "Cambio del periodo", "amount": change, "level": "subtotal"},
        ],
        "total": {"label": "Dinero al terminar", "amount": opening + change},
    }


GROUPS = {
    "customers": "Cobros a clientes",
    "customer_advances": "Anticipos de clientes",
    "guarantees": "Garantías devueltas",
    "suppliers": "Pagos a proveedores",
    "salaries_payable": "Pagos de nómina",
    "payroll_contributions": "Aportes de nómina",
    "taxes_payable": "Impuestos",
    "loans": "Préstamos y cuotas",
    "advances_paid": "Anticipos y avances entregados",
    "bank_fees": "Gastos del banco",
    "interest_expense": "Intereses",
    "interest_income": "Rendimientos",
    "capital": "Aportes de socios",
    "dividends_payable": "Dividendos",
    "unidentified_deposits": "Consignaciones por identificar",
    "opening": "Saldo de apertura",
}
CASH = ["petty_cash", "bank_transit"]


def cash_accounts(org):
    own = (
        BankAccount.objects.filter(org=org)
        .exclude(ledger_account=None)
        .exclude(kind="card")
        .values_list("ledger_account", flat=True)
    )
    return set(own) | set(Account.objects.filter(org=org, semantic__in=[*CASH, "bank"]).values_list("pk", flat=True))


def _cash_at(org, until):
    t = JournalLine.objects.filter(org=org, account__in=cash_accounts(org), date__lte=until).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (t["d"] or ZERO) - (t["c"] or ZERO)


def _cash_moves(org, since, until):
    own = cash_accounts(org)
    entries = (
        JournalEntry.objects.filter(org=org, lines__account__in=own, date__range=(since, until))
        .distinct()
        .prefetch_related("lines__account")
    )
    for e in entries:
        lines = list(e.lines.all())
        net = sum((x.debit - x.credit for x in lines if x.account_id in own), ZERO)
        if not net:
            continue
        others = [x for x in lines if x.account_id not in own and (x.credit - x.debit) * net > 0]
        main = max(others, key=lambda x: abs(x.credit - x.debit))
        key = main.account.semantic or main.account.code
        yield key, GROUPS.get(main.account.semantic, main.account.name), net, e


@report(
    "projects",
    "Resultado de cada proyecto",
    "Contrato, avance, cobros y costos de cada proyecto a la misma fecha.",
    "project.read",
    ("until",),
)
def projects(org, p):
    until = p.get("until") or date.today()
    rows = []
    for x in Project.objects.filter(org=org, **p.get("_projects", {})).order_by("code"):
        f = financials(x, until)
        m = {k["key"]: k["value"] for k in f["measures"]}
        rows.append(
            {
                "label": str(x),
                "contract": f["contract"]["current"],
                "income": m["recognized"],
                "cost": f["cost"]["spent"],
                "amount": f["cost"]["result"],
                "margin": f["cost"]["margin"],
                "receivable": m["receivable"],
                "cash": m["cash"],
                "link": {"resource": "projects", "id": str(x.pk)},
                "drill": {"project": str(x.pk), "until": str(until)},
            }
        )
    fields = ("contract", "income", "cost", "amount", "receivable", "cash")
    return {
        "columns": [
            col("label", "Proyecto", "text"),
            col("contract", "Contrato"),
            col("income", "Ingreso en libros"),
            col("cost", "Costo"),
            col("amount", "Resultado"),
            col("margin", "Margen", "percent"),
            col("receivable", "Por cobrar"),
            col("cash", "Recibido"),
        ],
        "rows": rows,
        "total": {"label": "Total", **{k: total(rows, k) for k in fields}},
    }


@report(
    "lab_margin",
    "Costo y margen del laboratorio",
    "Ventas externas y trabajos internos, por separado.",
    "lab.read",
    ("since", "until"),
)
def lab_margin(org, p):
    since, until = span(p)
    rows = []
    for o in (
        ServiceOrder.objects.filter(org=org, date__range=(since, until))
        .exclude(status="cancelled")
        .select_related("party", "project")
        .order_by("kind", "number")
    ):
        c = order_costs(o)
        rows.append(
            {
                "label": str(o),
                "type": o.get_kind_display(),
                "samples": c["samples"],
                "revenue": c["revenue"] if o.kind != "internal" else None,
                "cost": c["total"],
                "per_sample": c["per_sample"],
                "amount": c["result"],
                "margin": c["margin"],
                "note": c["margin_note"] or c["per_sample_note"],
                "internal": o.kind == "internal",
                "link": {"resource": "lab-orders", "id": str(o.pk)},
                "drill": {"order": str(o.pk)},
            }
        )
    ext = [r for r in rows if not r["internal"]]
    inner = [r for r in rows if r["internal"]]
    out = [
        *ext,
        {
            "label": "Ventas externas",
            "revenue": total(ext, "revenue"),
            "cost": total(ext, "cost"),
            "amount": total(ext, "amount"),
            "level": "subtotal",
        },
        *inner,
        {"label": "Trabajos internos (costo de los proyectos)", "cost": total(inner, "cost"), "level": "subtotal"},
    ]
    return {
        "columns": [
            col("label", "Orden", "text"),
            col("samples", "Muestras", "number"),
            col("revenue", "Venta sin IVA"),
            col("cost", "Costo"),
            col("per_sample", "Costo por muestra", average=True),
            col("amount", "Resultado"),
            col("margin", "Margen", "percent"),
            col("note", "Nota", "text"),
        ],
        "rows": out,
        "total": {"label": "Costo total del laboratorio", "cost": total(rows, "cost")},
    }


@report(
    "taxes",
    "Impuestos en los libros",
    "Saldos de impuestos registrados e ingresos por municipio. No es una declaración.",
    "tax.read",
    ("since", "until"),
)
def taxes(org, p):
    from modules.compliance.services import municipal_income

    since, until = span(p)
    wanted = {
        "vat_payable",
        "vat_deductible",
        "withholdings_payable",
        "withholdings_receivable",
        "taxes_payable",
        "payroll_contributions",
    }
    ids = {str(a.pk) for a in Account.objects.filter(org=org, semantic__in=wanted)}
    rows = [r for r in _accounts(org, since, until, ["asset", "liability"]) if r["drill"]["account"] in ids]
    places = [
        {
            "label": f"Ingresos en {x['label']}",
            "amount": Decimal(x["amount"]),
            "drill": {"municipality": x["filters"]["municipality"], "since": str(since), "until": str(until)},
        }
        for x in municipal_income(org, since, until)
    ]
    return {
        "columns": [NAME, col("amount", "Valor")],
        "rows": [
            *rows,
            {"label": "Ingresos facturados por municipio", "amount": total(places), "level": "subtotal"},
            *places,
        ],
        "note": "Estos valores salen de los libros. Una persona competente debe revisarlos antes de declarar.",
    }


def forecast(org, delay=0, today=None):
    """Thirteen weeks with dated promises only. Assumptions travel with the figures."""
    today = today or date.today()
    monday = today - timedelta(days=today.weekday())
    weeks = [{"start": monday + timedelta(weeks=i), "in": ZERO, "out": ZERO, "items": []} for i in range(13)]

    def put(day, amount, label, resource, pk):
        i = max(0, (day - monday).days // 7)
        if i < 13 and amount:
            weeks[i]["in" if amount > 0 else "out"] += abs(amount)
            weeks[i]["items"].append(
                {"label": label, "amount": amount, "resource": resource, "id": str(pk), "date": day}
            )

    for i in Invoice.objects.filter(org=org, posted=True, settled__lt=F("total")).select_related("party"):
        due = i.promise_date or i.due_date or today
        # Nobody pays an overdue invoice today by magic: without a promise it is expected four weeks from now.
        due = today + timedelta(weeks=4) if due < today else due
        put(due + timedelta(days=delay), i.expected_cash, str(i), "invoices", i.pk)
    for b in Bill.objects.filter(org=org, status="posted").select_related("supplier"):
        if b.balance:
            put(max(b.due_date or today, today), -b.balance, str(b), "bills", b.pk)
    for q in LoanInstallment.objects.filter(org=org, paid=False).select_related("loan"):
        put(max(q.due_date, today), -q.total, str(q), "installments", q.pk)
    run = (
        PayrollRun.objects.filter(org=org, kind="monthly", status__in=["approved", "posted"])
        .order_by("-year", "-month")
        .first()
    )
    if run:
        cost = sum((s.net + s.employer for s in run.slips.all()), ZERO)
        for i in range(4):
            m = today.month - 1 + i
            put(
                date(today.year + m // 12, m % 12 + 1, 28),
                -cost,
                f"Nómina estimada según {run}",
                "payroll-runs",
                run.pk,
            )
    bank = [a for a in BankAccount.objects.filter(org=org, kind="bank").exclude(ledger_account=None)]
    t = JournalLine.objects.filter(org=org, account__in=[b.ledger_account_id for b in bank], date__lte=today).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    running = opening = (t["d"] or ZERO) - (t["c"] or ZERO)
    for w in weeks:
        running += w["in"] - w["out"]
        w["closing"] = running
    return {"opening": opening, "weeks": weeks, "delay": delay}


@report(
    "cash",
    "Caja de las próximas 13 semanas",
    "Parte del dinero en bancos y suma solo cobros y pagos con fecha.",
    "bank.read",
    ("delay",),
)
def cash(org, p):
    f = forecast(org, p.get("delay") or 0)
    rows = [
        {
            "label": f"Semana del {w['start']:%d/%m/%Y}",
            "in": w["in"],
            "out": w["out"],
            "amount": w["closing"],
            "drill": {"week": str(w["start"]), "delay": f["delay"]},
        }
        for w in f["weeks"]
    ]
    return {
        "columns": [
            col("label", "Semana", "text"),
            col("in", "Entradas"),
            col("out", "Salidas"),
            col("amount", "Queda", average=True),
        ],
        "rows": rows,
        "opening": f["opening"],
        "note": "Supuestos: las facturas vencidas sin compromiso se esperan dentro de cuatro semanas; la nómina se repite según la última aprobada; "
        "no incluye impuestos sin valor confirmado ni fondos restringidos.",
        "total": {"label": "Total", "in": total(rows, "in"), "out": total(rows, "out"), "amount": rows[-1]["amount"]},
    }


def build(org, key, params):
    r = REPORTS.get(key)
    if r is None:
        raise NotFound()
    params = params.dict() if hasattr(params, "dict") else dict(params)
    for name in ("since", "until"):
        if isinstance(params.get(name), str):
            try:
                params[name] = date.fromisoformat(params[name]) if params[name] else None
            except ValueError:
                raise DomainError("bad_date", "Escribe una fecha válida.", status=400) from None
    out = r["run"](org, params)
    return {
        "key": key,
        "title": r["title"],
        "explain": r["explain"],
        "params": r["params"],
        "until": params.get("until") or date.today(),
        "since": span(params)[0] if "since" in r["params"] else None,
        **out,
    }


# --- Drilldown -----------------------------------------------------------------------------------------------------
def _source(entry):
    model = next((m for m in RESOURCE if m._meta.label_lower == entry.source_model), None)
    return (
        {"resource": RESOURCE[model], "id": str(entry.source_id)}
        if model
        else {"resource": "entries", "id": str(entry.pk)}
    )


def _row(label, amount, day, resource, pk, detail="", entry=None):
    return {
        "label": label,
        "amount": amount,
        "date": day,
        "resource": resource,
        "id": str(pk),
        "detail": detail,
        "entry": entry,
    }


def _entry_lines(qs, sign):
    out = []
    for x in qs.select_related("entry", "account", "party", "project").order_by("date", "id"):
        s = _source(x.entry)
        dims = " · ".join(str(d) for d in (x.party, x.project) if d)
        out.append(
            _row(
                x.entry.memo,
                sign * (x.debit - x.credit),
                x.date,
                s["resource"],
                s["id"],
                f"{x.account}" + (f" · {dims}" if dims else ""),
                str(x.entry_id),
            )
        )
    return out


def drilldown(org, key, q) -> dict:
    """Rows whose sum is exactly the figure that was clicked."""
    since = date.fromisoformat(q["since"]) if q.get("since") else date(2000, 1, 1)
    until = date.fromisoformat(q["until"]) if q.get("until") else date.today()
    base = JournalLine.objects.filter(org=org, date__range=(since, until))
    if q.get("entry"):
        entry = JournalEntry.objects.filter(org=org, pk=q["entry"]).first()
        if entry is None:
            raise NotFound()
        rows = _entry_lines(entry.lines.all(), 1)
    elif q.get("account"):
        account = Account.objects.filter(org=org, pk=q["account"]).first()
        if account is None:
            raise NotFound()
        sign = 1 if key == "trial_balance" or account.kind in DEBIT_KINDS else -1
        side = q.get("field") if key == "trial_balance" and q.get("field") in ("debit", "credit") else None
        lines = base.filter(account=account, **({f"{side}__gt": 0} if side else {}))
        rows = _entry_lines(lines, -1 if side == "credit" else sign)
    elif q.get("report") == "pnl":
        rows = _entry_lines(base.filter(account__kind__in=["income", "cost", "expense"]), -1)
    elif q.get("semantic"):
        rows = _entry_lines(base.filter(account__semantic=q["semantic"]), 1 if q.get("side") == "debit" else -1)
    elif key == "cash_flow":
        rows = [
            _row(e.memo, amount, e.date, _source(e)["resource"], _source(e)["id"], "", str(e.pk))
            for g, _, amount, e in _cash_moves(org, since, until)
            if g == q["group"]
        ]
    elif key in ("receivables", "payables"):
        docs = (
            Invoice.objects.filter(org=org, posted=True, date__lte=until)
            if key == "receivables"
            else Bill.objects.filter(org=org, status="posted", date__lte=until)
        )
        if q.get("party"):
            docs = docs.filter(**{"party" if key == "receivables" else "supplier": q["party"]})
        rows = []
        for d in docs:
            value = _balance_at(d, until)
            if value and q.get("bucket") in (None, "", "amount", bucket(d.due_date, until)):
                rows.append(
                    _row(
                        str(d),
                        value,
                        d.date,
                        RESOURCE[type(d)],
                        d.pk,
                        f"Vence el {d.due_date:%d/%m/%Y}" if d.due_date else "Sin vencimiento",
                    )
                )
    elif key == "projects":
        rows = _project_rows(org, q, until)
    elif key == "lab_margin":
        rows = _order_rows(org, q)
    elif key == "taxes":
        docs = Invoice.objects.filter(
            org=org, posted=True, date__range=(since, until), municipality=q.get("municipality", "")
        )
        rows = [_row(str(i), i.subtotal, i.date, "invoices", i.pk) for i in docs]
    elif key == "cash":
        week = next(
            (w for w in forecast(org, int(q.get("delay") or 0))["weeks"] if str(w["start"]) == q.get("week")), None
        )
        items = week["items"] if week else []
        side = q.get("field")
        rows = [
            _row(x["label"], x["amount"], x["date"], x["resource"], x["id"])
            for x in items
            if side not in ("in", "out") or (x["amount"] > 0) == (side == "in")
        ]
        if side == "out":
            rows = [{**r, "amount": -r["amount"]} for r in rows]
    else:
        raise NotFound()
    return {"rows": rows, "count": len(rows), "total": sum((r["amount"] for r in rows), ZERO)}


def _project_rows(org, q, until):
    from modules.finance.models import SettlementLine

    p = Project.objects.filter(org=org, pk=q.get("project")).first()
    if p is None:
        raise NotFound()
    field = {"income": "recognized", "amount": "result", "contract": "contract"}.get(
        q.get("field"), q.get("field") or "result"
    )
    lines = JournalLine.objects.filter(org=org, project=p, date__lte=until)
    if field == "recognized":
        return _entry_lines(lines.filter(account__kind="income"), -1)
    if field == "cost":
        return _entry_lines(lines.filter(account__kind__in=["cost", "expense"]), 1)
    if field in ("result", "margin"):
        return _entry_lines(lines.filter(account__kind__in=["income", "cost", "expense"]), -1)
    if field == "contract":
        return [
            _row(c.get_kind_display(), c.value, c.effective, "contract-changes", c.pk, c.description)
            for c in p.changes.filter(status="approved")
        ]
    if field in ("executed", "accepted"):
        claims = p.claims.filter(end__lte=until)
        claims = claims.filter(status="accepted") if field == "accepted" else claims.exclude(status="rejected")
        return [_row(str(c), c.subtotal, c.end, "claims", c.pk, c.get_status_display()) for c in claims]
    invoices = Invoice.objects.filter(project=p, posted=True, date__lte=until)
    if field == "billed":
        rows = [_row(str(i), i.subtotal, i.date, "invoices", i.pk) for i in invoices]
        return rows + [
            _row(str(n), -n.subtotal, n.date, "invoices", i.pk, n.reason)
            for i in invoices
            for n in i.notes.filter(posted=True, date__lte=until)
        ]
    if field == "receivable":
        return [_row(str(i), i.balance, i.date, "invoices", i.pk) for i in invoices if i.balance]
    if field == "cash":
        cash_lines = SettlementLine.objects.filter(
            invoice__project=p, kind="cash", settlement__status="confirmed", settlement__date__lte=until
        )
        return [
            _row(str(x.invoice), x.amount, x.settlement.date, "invoices", x.invoice_id, f"Recibo {x.settlement.number}")
            for x in cash_lines.select_related("settlement", "invoice__party")
        ]
    raise NotFound()


def _order_rows(org, q):
    order = ServiceOrder.objects.filter(org=org, pk=q.get("order")).first()
    if order is None:
        raise NotFound()
    costs = [
        _row(str(c), c.amount or ZERO, c.date, "lab-orders", order.pk, "Falta el valor" if c.amount is None else "")
        for c in order.costs.order_by("date")
    ]
    if q.get("field") == "cost":
        return costs
    sales = [
        _row(str(i), i.subtotal, i.date, "invoices", i.pk)
        for i in Invoice.objects.filter(order=order).exclude(prep_status="void")
    ]
    sales += [
        _row(str(n), -n.subtotal, n.date, "invoices", n.invoice_id)
        for i in Invoice.objects.filter(order=order)
        for n in i.notes.filter(posted=True)
    ]
    return sales if q.get("field") == "revenue" else sales + [{**c, "amount": -c["amount"]} for c in costs]
