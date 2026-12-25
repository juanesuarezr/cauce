"""Rules "when this happens, if that holds, do this". Triggers, fields and actions come from closed lists."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import enqueue, handles
from core.models import Job, audit
from core.money import ZERO, cop
from core.permissions import ROLES, can, require
from django.apps import apps
from django.db.models import F, Sum

from modules.files.services import missing_fields, nit_base
from modules.finance import bank
from modules.finance.models import BankLine, Bill, Invoice, Party, PurchaseOrder
from modules.finance.services import bill_from_document, bill_gaps, return_bill, submit_bill
from modules.inventory.models import StockLot
from modules.lab.services import billing_rows
from modules.ledger.models import JournalEntry, JournalLine, Period
from modules.projects.models import ContractDocument
from modules.projects.services import claim_check

from .models import Alert, AutomationLog, AutomationRule

TEXT, MONEY, CHOICE = "text", "money", "choice"
OPS = {"eq": "es igual a", "ne": "es distinto de", "gt": "es mayor que", "lt": "es menor que", "contains": "contiene"}
OPS_BY_TYPE = {TEXT: ["eq", "ne", "contains"], CHOICE: ["eq", "ne"], MONEY: ["gt", "lt", "eq"]}

# trigger: (label, model, {field: (label, type)})
TRIGGERS = {
    "document.received": (
        "Llega una factura o soporte",
        "files.document",
        {
            "total": ("Total", MONEY),
            "issuer_nit": ("NIT del proveedor", TEXT),
            "issuer_name": ("Proveedor", TEXT),
            "status": ("Estado", CHOICE),
        },
    ),
    "bill.drafted": (
        "Se crea el borrador de un gasto",
        "finance.bill",
        {
            "total": ("Total", MONEY),
            "supplier__nit": ("NIT del proveedor", TEXT),
            "supplier__name": ("Proveedor", TEXT),
            "vat": ("IVA", MONEY),
        },
    ),
    "bill.submitted": (
        "Un gasto pasa a revisión",
        "finance.bill",
        {"total": ("Total", MONEY), "supplier__nit": ("NIT del proveedor", TEXT)},
    ),
    "bill.returned": (
        "Un gasto se devuelve para corregir",
        "finance.bill",
        {"total": ("Total", MONEY), "supplier__nit": ("NIT del proveedor", TEXT)},
    ),
    "bill.posted": (
        "Se aprueba un gasto",
        "finance.bill",
        {"total": ("Total", MONEY), "supplier__name": ("Proveedor", TEXT)},
    ),
    "invoice.posted": (
        "Se registra una factura de venta",
        "finance.invoice",
        {"total": ("Total", MONEY), "party__name": ("Cliente", TEXT)},
    ),
    "invoice.overdue": (
        "Vence una factura de venta",
        "finance.invoice",
        {"total": ("Total", MONEY), "party__name": ("Cliente", TEXT)},
    ),
    "bill.due": (
        "Se acerca el vencimiento de un proveedor",
        "finance.bill",
        {"total": ("Total", MONEY), "supplier__name": ("Proveedor", TEXT)},
    ),
    "claim.accepted": ("El cliente acepta un acta", "projects.progressclaim", {"subtotal": ("Valor", MONEY)}),
    "milestone.near": ("Se acerca un hito", "projects.milestone", {"name": ("Entregable", TEXT)}),
    "report.delivered": ("Se entrega un informe de laboratorio", "lab.reportversion", {"code": ("Código", TEXT)}),
    "sample.exception": ("Se rechaza una muestra", "lab.sample", {"status": ("Estado", CHOICE)}),
    "statement.imported": ("Se recibe un extracto", "finance.statement", {}),
    "stock.moved": ("Cambia el inventario", "inventory.stocklot", {"quantity": ("Cantidad", MONEY)}),
    "expense.submitted": ("Se envía un gasto menor", "finance.expense", {"amount": ("Valor", MONEY)}),
    "payment.prepared": ("Se prepara un pago", "finance.paymentintent", {"amount": ("Valor", MONEY)}),
    "payment.changed": ("Cambia un pago aprobado", "finance.paymentintent", {"amount": ("Valor", MONEY)}),
    "month.ended": ("Termina el mes", "ledger.period", {}),
    "rule.changed": ("Cambia una regla fiscal", "compliance.ruleversion", {"key": ("Regla", TEXT)}),
}


@dataclass
class Action:
    label: str
    run: Callable
    cap: str = "task.read"
    params: dict = field(default_factory=dict)  # name -> (label, type)
    models: tuple = ()  # empty: any trigger
    emits: str = ""
    opposite: str = ""


def alert(org, obj, title, cause, role=""):
    """One open alert per record and cause, however many times the cause repeats."""
    row, new = Alert.objects.get_or_create(
        org=org,
        model=obj._meta.label_lower,
        object_id=obj.pk,
        cause=cause[:60],
        done=False,
        defaults={"title": title[:300], "role": role},
    )
    if not new and row.title != title[:300]:
        row.title = title[:300]
        row.save()
    return row


def _notify(rule, obj, params):
    alert(rule.org, obj, params.get("message") or f"{rule.name}: {obj}", f"rule-{rule.pk}", params.get("role", ""))
    return "exception", "Se creó un pendiente para revisar."


def _draft_bill(rule, doc, params):
    if doc.status != "review" or doc.conflicts or getattr(doc, "bill", None):
        return "skipped", "El documento tiene una comparación pendiente o ya se registró."
    if missing_fields(doc):
        return "exception", "Faltan datos en el documento."
    past = history(doc)
    bill = bill_from_document(
        doc, project=doc.suggested_project, account=past["account_obj"], cost_center=past["cost_center_obj"]
    )
    return "done", f"Se preparó el borrador del gasto {bill.number}."


def _submit(rule, bill, params):
    if bill.status not in ("draft", "returned"):
        return "skipped", "El gasto ya no está en borrador."
    if gaps := bill_gaps(bill):
        return "exception", "Falta completar: " + "; ".join(gaps.values())
    submit_bill(bill)
    return "done", "Se envió a revisión. Una persona debe aprobarlo."


def _return(rule, bill, params):
    if bill.status != "review":
        return "skipped", "El gasto no está en revisión."
    return_bill(bill, params.get("message") or rule.name)
    return "done", "Se devolvió para corregir."


ACTIONS = {
    "notify": Action(
        "Crear un pendiente",
        _notify,
        params={"message": ("Qué debe revisar la persona", TEXT), "role": ("A quién se le muestra", "role")},
    ),
    "draft_bill": Action(
        "Preparar el borrador del gasto", _draft_bill, "bill.write", models=("files.document",), emits="bill.drafted"
    ),
    "submit_bill": Action(
        "Enviar el gasto a revisión",
        _submit,
        "bill.write",
        models=("finance.bill",),
        emits="bill.submitted",
        opposite="return_bill",
    ),
    "return_bill": Action(
        "Devolver el gasto para corregir",
        _return,
        "bill.post",
        {"message": ("Motivo", TEXT)},
        ("finance.bill",),
        "bill.returned",
        "submit_bill",
    ),
}


# --- Conditions ----------------------------------------------------------------------------------------------------
def value_of(obj, name):
    for part in name.split("__"):
        obj = getattr(obj, part, None)
    return obj


def holds(conditions, obj) -> bool:
    for c in conditions:
        left, right = value_of(obj, c["field"]), c["value"]
        if left is None:
            return False
        if isinstance(left, Decimal):
            right = Decimal(right)
            ok = {"gt": left > right, "lt": left < right, "eq": left == right}[c["op"]]
        else:
            a, b = str(left).lower(), str(right).lower()
            ok = {"eq": a == b, "ne": a != b, "contains": b in a}[c["op"]]
        if not ok:
            return False
    return True


def overlap(a, b) -> bool:
    """False only when two condition lists clearly cannot both hold."""
    for x in a:
        for y in b:
            if x["field"] != y["field"]:
                continue
            ops = {x["op"]: x["value"], y["op"]: y["value"]}
            if x["op"] == y["op"] == "eq" and x["value"] != y["value"]:
                return False
            if set(ops) == {"gt", "lt"} and Decimal(ops["gt"]) >= Decimal(ops["lt"]):
                return False
            if set(ops) == {"eq", "ne"} and ops["eq"] == ops["ne"]:
                return False
    return True


def validate(rule: AutomationRule):
    """Rejects unknown triggers, fields, operators, actions, missing permissions, cycles and contradictions."""
    if rule.trigger not in TRIGGERS:
        raise DomainError("bad_trigger", "Elige un evento de la lista.", fields={"trigger": "Elige un evento."})
    _, model, fields = TRIGGERS[rule.trigger]
    for i, c in enumerate(rule.conditions):
        if set(c) != {"field", "op", "value"} or c["field"] not in fields:
            raise DomainError(
                "bad_condition",
                "Una condición usa un dato que no está permitido.",
                fields={f"conditions.{i}": "Elige un dato de la lista."},
            )
        kind = fields[c["field"]][1]
        if c["op"] not in OPS_BY_TYPE[kind]:
            raise DomainError(
                "bad_operator",
                "Esa comparación no sirve para ese dato.",
                fields={f"conditions.{i}": "Elige otra comparación."},
            )
        if kind == MONEY:
            try:
                c["value"] = f"{Decimal(str(c['value'])):f}"
            except InvalidOperation as exc:
                raise DomainError(
                    "bad_value", "Escribe un número.", fields={f"conditions.{i}": "Escribe un número."}
                ) from exc
    action = ACTIONS.get(rule.action)
    if action is None:
        raise DomainError("bad_action", "Elige una acción de la lista.", fields={"action": "Elige una acción."})
    if action.models and model not in action.models:
        raise DomainError(
            "wrong_action",
            f"«{action.label}» no se puede usar con ese evento.",
            fields={"action": "Elige otra acción."},
        )
    if extra := set(rule.params) - set(action.params):
        raise DomainError("bad_params", f"Detalles no permitidos: {', '.join(sorted(extra))}.")
    if rule.approval_role and rule.approval_role not in ROLES:
        raise DomainError("bad_role", "Elige un perfil de la lista.", fields={"approval_role": "Elige un perfil."})
    if not can(current().membership, action.cap):
        raise DomainError(
            "action_forbidden",
            f"Tu perfil no puede «{action.label.lower()}», así que tampoco una regla tuya.",
            status=403,
        )
    active = [
        r for r in AutomationRule.objects.filter(org=rule.org, status="active", builtin=False).exclude(pk=rule.pk)
    ]
    for other in active:
        if (
            other.trigger == rule.trigger
            and other.action == rule.action
            and other.conditions == rule.conditions
            and other.params == rule.params
        ):
            raise Conflict("same_rule", f"Ya existe una regla igual: «{other.name}».")
        if (
            other.trigger == rule.trigger
            and other.action == action.opposite
            and overlap(rule.conditions, other.conditions)
        ):
            raise Conflict(
                "contradiction",
                f"Esta regla contradice a «{other.name}»: las dos se cumplirían para el mismo registro.",
            )
    edges = {}
    for r in [*active, rule]:
        if ACTIONS[r.action].emits:
            edges.setdefault(r.trigger, set()).add(ACTIONS[r.action].emits)
    seen, stack = set(), list(edges.get(rule.trigger, ()))
    while stack:
        event = stack.pop()
        if event == rule.trigger:
            raise Conflict("cycle", "Esta regla se activaría a sí misma sin fin. Cambia el evento o la acción.")
        if event not in seen:
            seen.add(event)
            stack += edges.get(event, ())


def simulate(rule: AutomationRule, limit=500) -> dict:
    """What it would have touched, without touching anything."""
    validate(rule)
    model = apps.get_model(TRIGGERS[rule.trigger][1])
    rows = model.objects.filter(org=rule.org).order_by("-created_at")[:limit]
    hits = [o for o in rows if holds(rule.conditions, o)]
    return {
        "examined": len(rows),
        "affected": len(hits),
        "action": ACTIONS[rule.action].label,
        "sample": [{"id": str(o.pk), "label": str(o)} for o in hits[:10]],
    }


# --- Built-in recipes ----------------------------------------------------------------------------------------------
RECIPES: dict[str, tuple[str, str, Callable]] = {}


def recipe(key, trigger, name):
    def decorate(fn):
        RECIPES[key] = (trigger, name, fn)
        return fn

    return decorate


def history(doc) -> dict:
    """How this supplier's earlier bills were recorded, and what looks different now."""
    past = list(
        Bill.objects.filter(org=doc.org, supplier__nit=nit_base(doc.issuer_nit), status="posted")
        .select_related("account", "cost_center")
        .order_by("-date")[:12]
    )
    out = {"count": len(past), "account_obj": None, "cost_center_obj": None, "notes": [], "evidence": []}
    if not past:
        return out
    for attr in ("account", "cost_center"):
        values = [getattr(b, attr) for b in past if getattr(b, attr)]
        if values:
            top = max(set(values), key=lambda v: (values.count(v), str(v)))
            out[f"{attr}_obj"] = top
            out["evidence"].append(f"{values.count(top)} de {len(past)} facturas anteriores usaron «{top}».")
    average = sum((b.total for b in past), ZERO) / len(past)
    if doc.total and average and abs(doc.total - average) > average / 2:
        out["notes"].append(
            f"El valor se aparta del promedio de este proveedor, que es {cop(average.quantize(Decimal('0.01')))}."
        )
    if past[0].supplier.bank_accounts.filter(status="pending").exists():
        out["notes"].append("La cuenta bancaria de este proveedor cambió y falta verificarla.")
    return out


@recipe("intake", "document.received", "Leer y comparar cada documento que llega")
def _intake(org, doc):
    why = []
    if doc.conflicts:
        why.append("los soportes no coinciden en " + ", ".join(c["field"] for c in doc.conflicts))
    if doc.possible_duplicate_of_id:
        why.append("se parece a otra factura registrada")
    if (
        doc.kind == "bill"
        and doc.issuer_nit
        and not Party.objects.filter(org=org, nit=nit_base(doc.issuer_nit)).exists()
    ):
        why.append("el proveedor es nuevo")
    if gaps := missing_fields(doc):
        why.append("faltan datos o no cuadra el total" if "total" in gaps else "faltan datos")
    if why:
        return "exception", "Revisa el documento: " + ", ".join(why) + "."
    return "done", "Leímos el documento y no encontramos diferencias."


@recipe("supplier_history", "document.received", "Sugerir cuenta y centro de costo según el historial")
def _supplier_history(org, doc):
    past = history(doc)
    if not past["count"]:
        return "skipped", "No hay facturas anteriores de este proveedor."
    if past["notes"]:
        return "exception", " ".join(past["notes"])
    return "done", " ".join(past["evidence"]) or "Hay historial, pero sin cuenta ni centro de costo."


@recipe("bill_booked", "bill.posted", "Crear la cuenta por pagar al aprobar un gasto")
def _bill_booked(org, bill):
    entry = JournalEntry.objects.filter(
        org=org, source_model="finance.bill", source_id=bill.pk, reversed_by=None
    ).first()
    if entry is None:
        return "exception", "El gasto está aprobado y no tiene asiento."
    where = f" en {bill.project}" if bill.project else ""
    due = f", vence el {bill.due_date:%d/%m/%Y}" if bill.due_date else ". Falta la fecha de vencimiento"
    return (
        "done" if bill.due_date else "exception"
    ), f"Asiento {entry.number} y cuenta por pagar de {cop(bill.balance)}{where}{due}."


@recipe("milestone", "milestone.near", "Preparar los soportes de un hito cercano")
def _milestone(org, m):
    p = m.project
    pending = list(
        ContractDocument.objects.filter(project=p, status__in=["pending", "rejected"]).values_list("name", flat=True)
    )
    why = []
    if p.status == "suspended":
        why.append("el contrato está suspendido")
    if p.changes.filter(status="draft").exists():
        why.append("hay un cambio sin firmar")
    if p.claimed > p.contract_value:
        why.append("las actas superan el contrato")
    text = f"Vence el {m.due_date:%d/%m/%Y}. " + (
        f"Faltan: {', '.join(pending)}." if pending else "No hay documentos pendientes."
    )
    return ("exception", text + " Atención: " + ", ".join(why) + ".") if why else ("done", text)


@recipe("report_billing", "report.delivered", "Proponer el cobro cuando se entrega un informe")
def _report_billing(org, report):
    order = report.order
    if order.kind == "internal":
        return "exception", "Este trabajo se incluirá en el costo del proyecto. No se creará otra venta."
    rows = billing_rows(order)
    left = sum((r["amount"] for r in rows), ZERO)
    mismatch = [i.concept for i in order.items.all() if i.reported != i.authorized]
    if mismatch:
        return "exception", "Lo reportado no coincide con lo autorizado en: " + ", ".join(mismatch) + "."
    if not left:
        return "skipped", "No queda nada por cobrar en esta orden."
    return "done", f"Se pueden cobrar {cop(left)} antes de impuestos."


@recipe("claim_billing", "claim.accepted", "Proponer la factura de un acta aceptada")
def _claim_billing(org, claim):
    inv = Invoice.objects.filter(claim=claim).first()
    if inv:
        return "exception", f"El acta ya tiene una factura: {inv}."
    if check := claim_check(claim)["excess"]:
        return "exception", f"El acta supera el contrato por {cop(check)}."
    if not claim.vat_basis:
        return (
            "exception",
            "Falta el sustento del IVA y confirmar la fecha fiscal. Son decisiones aparte de la aceptación.",
        )
    return (
        "done",
        f"Lista para facturar. Deben llegar al banco {cop(claim.expected_cash)}. Confirma la fecha fiscal por separado.",
    )


def _lines(statement, incoming):
    rows = BankLine.objects.filter(statement=statement).exclude(status="matched").select_related("bank_account")
    return rows.filter(amount__gt=0) if incoming else rows.filter(amount__lt=0)


@recipe("incoming_cash", "statement.imported", "Buscar la factura de cada abono")
def _incoming(org, st):
    found = doubts = 0
    for line in _lines(st, True):
        options = [o for o in bank.candidates(line) if o["kind"] == "invoice"]
        found += bool(bank.unambiguous(options))
        doubts += not bank.unambiguous(options)
    if not found and not doubts:
        return "skipped", "El extracto no trae abonos por aclarar."
    text = f"{found} abonos tienen una sola factura posible y {doubts} necesitan que elijas."
    return ("exception" if doubts else "done"), text


@recipe("statement", "statement.imported", "Sugerir traslados y gastos del banco")
def _statement(org, st):
    transfers = fees = other = 0
    for line in _lines(st, False):
        text = line.description.lower()
        options = bank.candidates(line)
        if any(o["kind"] == "transfer" for o in options):
            transfers += 1
        elif any(w in text for w in ("comision", "comisión", "4x1000", "gmf", "gravamen", "cuota de manejo")):
            fees += 1
        elif not options:
            other += 1
    if not (transfers or fees or other):
        return "skipped", "No hay salidas por aclarar."
    text = f"Posibles traslados propios: {transfers}. Posibles gastos del banco: {fees}. Sin explicación: {other}."
    return ("exception" if transfers or other else "done"), text


@recipe("supplier_due", "bill.due", "Proponer los pagos que vencen")
def _supplier_due(org, bill):
    cash = JournalLine.objects.filter(org=org, account__bankaccount__kind="bank").aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    have = (cash["d"] or ZERO) - (cash["c"] or ZERO)
    why = []
    if bill.dispute:
        why.append("el proveedor tiene una observación")
    if not bill.supplier.bank_accounts.filter(status="verified").exists():
        why.append("no hay una cuenta bancaria verificada")
    if have < bill.balance:
        why.append(f"en bancos hay {cop(have)}")
    text = f"Vence el {bill.due_date:%d/%m/%Y} por {cop(bill.balance)}."
    return (
        ("exception", text + " Antes de pagar: " + ", ".join(why) + ".")
        if why
        else ("done", text + " Se puede incluir en el próximo pago.")
    )


@recipe("collection", "invoice.overdue", "Preparar la gestión de una factura vencida")
def _collection(org, inv):
    why = []
    if inv.dispute:
        why.append("hay una disputa abierta")
    if inv.promise_date and inv.promise_date >= date.today():
        why.append(f"hay un acuerdo de pago para el {inv.promise_date:%d/%m/%Y}")
    if BankLine.objects.filter(org=org, amount__in=[inv.expected_cash, inv.balance]).exclude(status="matched").exists():
        why.append("hay una consignación por el mismo valor sin aclarar")
    if why:
        return "exception", "No envíes el recordatorio todavía: " + ", ".join(why) + "."
    if not inv.next_action:
        inv.next_action = "Llamar o escribir al cliente. El borrador del recordatorio está listo."
        inv.save()
    return "done", f"Preparamos el recordatorio por {cop(inv.expected_cash)}. No se envió nada."


@recipe("restock", "stock.moved", "Avisar cuando falte un insumo")
def _restock(org, lot):
    item = lot.item
    lots = StockLot.objects.filter(item=item)
    have, held = lots.aggregate(q=Sum("quantity"), r=Sum("reserved")).values()
    free = (have or ZERO) - (held or ZERO)
    old = lots.filter(quantity__gt=0, expires__lt=date.today()).exists()
    if free >= item.minimum and not old:
        return "skipped", "Hay existencias suficientes."
    if old:
        return "exception", f"Hay un lote vencido de {item} pendiente de baja."
    open_po = PurchaseOrder.objects.filter(org=org, status="open", description__icontains=item.name).first()
    if open_po:
        return "exception", f"Ya hay una compra abierta: {open_po}."
    alert(
        org,
        item,
        f"Quedan {free.normalize():f} {item.unit} de {item}. Repón al menos {(item.minimum - free).normalize():f}.",
        "restock",
        "laboratorio",
    )
    return "done", f"Propusimos reponer {(item.minimum - free).normalize():f} {item.unit}."


@recipe("month_end", "month.ended", "Revisar qué falta para cerrar el mes")
def _month_end(org, period):
    from .detectors import preflight

    checks = [c for c in preflight(period) if c["count"]]
    if not checks:
        return "done", "Todo coincide. El mes está listo para aprobar."
    return "exception", "Antes de cerrar: " + ", ".join(f"{c['title'].lower()} ({c['count']})" for c in checks) + "."


@recipe("rule_change", "rule.changed", "Mostrar qué afecta un cambio de regla fiscal")
def _rule_change(org, rule):
    closed = Period.objects.filter(org=org, status="closed")
    touched = [str(p) for p in closed if rule.valid_from and date(p.year, p.month, 28) >= rule.valid_from]
    drafts = Bill.objects.filter(
        org=org, status__in=["draft", "review"], date__gte=rule.valid_from or date.today()
    ).count()
    text = f"{rule.jurisdiction}. Borradores en esas fechas: {drafts}."
    if touched:
        return "exception", text + " Hay meses cerrados en su vigencia: " + ", ".join(touched) + ". No se recalcularon."
    if rule.status != "verified":
        return "exception", text + " La fuente todavía no está validada."
    return "done", text


@recipe("approval_void", "payment.changed", "Pedir nueva aprobación cuando cambia un pago")
def _approval_void(org, p):
    if p.status not in ("prepared", "approved"):
        return "exception", "El pago ya se envió. Cualquier cambio necesita una corrección formal."
    alert(
        org,
        p,
        f"El pago {p.number} cambió después de aprobarse. Necesita una nueva revisión.",
        "approval-void",
        "gerencia",
    )
    return "done", "Se anuló la aprobación anterior y se pidió una nueva."


def install(org):
    for key, (trigger, name, _) in RECIPES.items():
        AutomationRule.objects.get_or_create(
            org=org,
            action=f"recipe:{key}",
            builtin=True,
            defaults={"name": name, "trigger": trigger, "status": "active"},
        )


# --- Execution -----------------------------------------------------------------------------------------------------
@handles("*")
def automations(job: Job):
    if job.kind not in TRIGGERS:
        return None
    out = []
    model = apps.get_model(TRIGGERS[job.kind][1])
    obj = model.objects.filter(org=job.org, pk=job.payload["id"]).first()
    if obj is None:
        return None
    for rule in AutomationRule.objects.filter(org=job.org, trigger=job.kind, status__in=["active", "paused"]).order_by(
        "created_at"
    ):
        log = AutomationLog.objects.filter(rule=rule, job=job).first()
        if log is None:
            log = AutomationLog(
                rule=rule,
                job=job,
                rule_number=rule.number,
                event=job.kind,
                model=obj._meta.label_lower,
                object_id=obj.pk,
                label=str(obj)[:300],
            )
            log.data = {f: str(value_of(obj, f) or "") for f in TRIGGERS[job.kind][2]}
            execute(rule, obj, log, held=rule.status == "paused")
            out.append(log.state)
    return out


def execute(rule, obj, log, held=False, approved=False):
    from django.db import transaction

    if held:
        log.state, log.result = "held", "La regla está en pausa. El evento quedó en espera."
    elif not rule.builtin and not holds(rule.conditions, obj):
        log.state, log.result = "skipped", "No se cumplió la condición."
    elif rule.approval_role and not approved:
        log.state, log.result = "held", f"Espera la aprobación de {ROLES[rule.approval_role]}."
        alert(
            rule.org, obj, f"«{rule.name}» espera tu aprobación para {obj}.", f"approve-{rule.pk}", rule.approval_role
        )
    else:
        try:
            with transaction.atomic():
                if rule.builtin:
                    log.state, log.result = RECIPES[rule.action.removeprefix("recipe:")][2](rule.org, obj)
                else:
                    log.state, log.result = ACTIONS[rule.action].run(rule, obj, rule.params)
        except DomainError as exc:
            log.state, log.result = "failed", exc.message
            if rule.on_error == "pause" and not rule.builtin:
                rule.status = "paused"
                rule.save()
            alert(rule.org, obj, f"«{rule.name}» no pudo terminar: {exc.message}", f"failed-{rule.pk}")
    log.result = log.result[:500]
    log.save()
    return log


def retry(log: AutomationLog, approved=False):
    """Safe to repeat: every action checks the record's current state before acting."""
    if log.state not in ("failed", "held", "exception"):
        raise Conflict("nothing_to_retry", "Esta ejecución ya terminó bien.")
    rule = log.rule
    if approved:
        if not rule.approval_role or rule.approval_role not in current().membership.roles:
            raise DomainError("wrong_role", "Esta aprobación le corresponde a otro perfil.", status=403)
    if rule.status == "paused":
        raise Conflict("rule_paused", "Primero reactiva la regla.")
    obj = apps.get_model(log.model).objects.filter(org=rule.org, pk=log.object_id).first()
    if obj is None:
        raise DomainError("gone", "El registro ya no existe.")
    if approved:
        Alert.objects.filter(
            org=rule.org, model=log.model, object_id=log.object_id, cause=f"approve-{rule.pk}", done=False
        ).update(done=True, note="Aprobada")
    return execute(rule, obj, log, approved=approved)


def activate(rule):
    require(current().membership, "rule.write")
    if not rule.builtin:
        validate(rule)
    rule.status = "active"
    rule.save()
    audit("automation.activate", rule)
    return rule


# --- Calendar ------------------------------------------------------------------------------------------------------
def daily(org, today=None):
    """Turns dates into events, once per record and date. Missed days are caught up on the next start."""
    today = today or date.today()

    def event(kind, obj, day):
        enqueue(org, kind, f"{obj.pk}:{day}", {"model": obj._meta.label_lower, "id": str(obj.pk)})

    from modules.projects.models import Milestone

    for m in Milestone.objects.filter(
        org=org, done_at=None, due_date__lte=today + timedelta(days=15), project__status__in=["active", "suspended"]
    ):
        event("milestone.near", m, m.due_date)
    for b in Bill.objects.filter(
        org=org, status="posted", due_date__lte=today + timedelta(days=7), settled__lt=F("total") - F("withholding")
    ):
        event("bill.due", b, b.due_date)
    for i in Invoice.objects.filter(org=org, posted=True, due_date__lt=today, settled__lt=F("total")):
        event("invoice.overdue", i, i.due_date)
    for lot in StockLot.objects.filter(org=org, quantity__gt=0, expires__lt=today):
        event("stock.moved", lot, f"expired-{lot.expires}")
    for p in Period.objects.filter(org=org, status="open"):
        if (p.year, p.month) < (today.year, today.month):
            event("month.ended", p, f"{today:%Y-%m}")


def catalog() -> dict:
    """What the visual editor may offer."""

    def choices(model, f):
        found = apps.get_model(model)._meta.get_field(f)
        return [{"value": k, "label": v} for k, v in found.choices or []]

    return {
        "triggers": [
            {
                "key": k,
                "label": label,
                "fields": [
                    {"key": f, "label": fl, "type": t, "choices": choices(model, f) if t == CHOICE else []}
                    for f, (fl, t) in fields.items()
                ],
            }
            for k, (label, model, fields) in TRIGGERS.items()
        ],
        "operators": {t: [{"key": o, "label": OPS[o]} for o in ops] for t, ops in OPS_BY_TYPE.items()},
        "actions": [
            {
                "key": k,
                "label": a.label,
                "triggers": [t for t, v in TRIGGERS.items() if not a.models or v[1] in a.models],
                "params": [{"key": p, "label": pl, "type": t} for p, (pl, t) in a.params.items()],
            }
            for k, a in ACTIONS.items()
        ],
        "roles": [{"value": k, "label": v} for k, v in ROLES.items()],
        "templates": [
            {
                "name": "Avisar a gerencia de gastos grandes",
                "trigger": "bill.submitted",
                "conditions": [{"field": "total", "op": "gt", "value": "5000000"}],
                "action": "notify",
                "params": {"message": "Hay un gasto grande por revisar", "role": "gerencia"},
            },
            {
                "name": "Preparar el gasto de un proveedor conocido",
                "trigger": "document.received",
                "conditions": [
                    {"field": "status", "op": "eq", "value": "review"},
                    {"field": "total", "op": "lt", "value": "1000000"},
                ],
                "action": "draft_bill",
                "params": {},
            },
        ],
    }
