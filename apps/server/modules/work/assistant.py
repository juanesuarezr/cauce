"""Local assistant. Figures always come from services; a local model may only choose which question was asked."""

import json
import os
import urllib.request
from datetime import date, timedelta

from core.models import SearchEntry, normalize
from core.money import ZERO, cop
from core.permissions import can

from modules.files.models import FieldEvidence
from modules.finance.models import Bill, Invoice

from . import reports

INTENTS = {
    "receivable": ("deben", "cartera", "por cobrar", "me adeudan", "clientes deben", "saldo de clientes"),
    "payable": ("debemos", "por pagar", "le debo", "deudas", "proveedores"),
    "margin": ("margen", "ganancia", "utilidad", "bajo el resultado", "rentab"),
    "cash": ("caja", "plata", "efectivo", "alcanza", "banco"),
    "difference": ("pago incompleto", "falta dinero", "llego menos", "abono parcial", "diferencia"),
}
HELP = {
    "receivable": "¿Cuánto nos deben?",
    "payable": "¿Cuánto debemos?",
    "margin": "¿Por qué bajó el margen?",
    "cash": "¿Nos alcanza la caja?",
    "difference": "¿Qué pagos llegaron incompletos?",
}
CAPS = {
    "receivable": "invoice.read",
    "payable": "bill.read",
    "margin": "ledger.read",
    "cash": "bank.read",
    "difference": "invoice.read",
}


def classify(question: str) -> str | None:
    text = normalize(question)
    if "nos deben" in text or "me deben" in text:
        return "receivable"
    return next((k for k, words in INTENTS.items() if any(w in text for w in words)), None) or _local_model(question)


def _local_model(question):
    """Optional Ollama on this same computer. It returns one label from a closed list and nothing else."""
    model = os.environ.get("CAUCE_OLLAMA_MODEL")
    if not model:
        return None
    schema = {"type": "object", "properties": {"intent": {"enum": [*INTENTS, "none"]}}, "required": ["intent"]}
    payload = {
        "model": model,
        "stream": False,
        "format": schema,
        "prompt": f"Clasifica la pregunta en una de {list(INTENTS)} o none. Pregunta: {question!r}",
    }
    request = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate", json.dumps(payload).encode(), {"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as r:  # noqa: S310 - fixed loopback address
            intent = json.loads(json.loads(r.read())["response"])["intent"]
    except (OSError, ValueError, KeyError):
        return None
    return intent if intent in INTENTS else None


def answer(ctx, question):
    intent = classify(question)
    out = {"question": question, "mode": "reglas locales", "date": date.today(), "currency": "COP"}
    if intent is None:
        return {
            **out,
            "text": "No tengo una respuesta calculada para esa pregunta. Estos registros se parecen a lo que escribiste.",
            "rows": _records(ctx, question),
            "examples": [HELP[k] for k, cap in CAPS.items() if can(ctx.membership, cap)],
        }
    if not can(ctx.membership, CAPS[intent]):
        return {
            **out,
            "text": "Tu perfil no permite ver esa información. Pídela a quien administra los accesos.",
            "rows": [],
        }
    return {**out, "intent": intent, **ANSWERS[intent](ctx.org)}


def _records(ctx, question):
    from core.api import RESOURCES

    words = [w for w in normalize(question).split() if len(w) > 3]
    out = []
    for word in words[:5]:
        for e in SearchEntry.objects.filter(org=ctx.org, text__contains=word)[:10]:
            res = next((r for r in RESOURCES.values() if r.model._meta.label_lower == e.model), None)
            if (
                res
                and can(ctx.membership, res.read)
                and res.queryset(ctx.org, ctx.membership).filter(pk=e.object_id).exists()
            ):
                out.append({"label": e.title, "resource": res.name, "id": str(e.object_id), "amount": None})
    return list({r["id"]: r for r in out}.values())[:8]


def _receivable(org):
    rows = [
        i
        for i in Invoice.objects.filter(org=org, posted=True).select_related("party").order_by("due_date")
        if i.balance > 0
    ]
    late = [i for i in rows if i.due_date and i.due_date < date.today()]
    total = sum((i.balance for i in rows), ZERO)
    text = f"Hoy te deben {cop(total)} en {len(rows)} facturas. De eso, {cop(sum((i.balance for i in late), ZERO))} ya venció."
    return {
        "text": text,
        "total": total,
        "filters": "Facturas registradas con saldo",
        "route": "/informes/receivables",
        "rows": [{"label": str(i), "resource": "invoices", "id": str(i.pk), "amount": i.balance} for i in rows[:20]],
    }


def _payable(org):
    rows = [
        b
        for b in Bill.objects.filter(org=org, status="posted").select_related("supplier").order_by("due_date")
        if b.balance > 0
    ]
    total = sum((b.balance for b in rows), ZERO)
    return {
        "text": f"Hoy debes {cop(total)} en {len(rows)} gastos aprobados.",
        "total": total,
        "filters": "Gastos aprobados con saldo",
        "route": "/informes/payables",
        "rows": [{"label": str(b), "resource": "bills", "id": str(b.pk), "amount": b.balance} for b in rows[:20]],
    }


def _margin(org):
    """Same number of days in both periods, and the accounts that moved the most."""
    today = date.today()
    start = today.replace(day=1)
    before = (start - timedelta(days=1)).replace(day=1)
    until = min(before + (today - start), start - timedelta(days=1))
    now = {
        r["label"]: r
        for r in reports.pnl(org, {"since": str(start), "until": str(today)})["rows"]
        if not r.get("level")
    }
    old = {
        r["label"]: r
        for r in reports.pnl(org, {"since": str(before), "until": str(until)})["rows"]
        if not r.get("level")
    }
    moves = sorted(
        ((k, now.get(k, {}).get("amount", ZERO) - old.get(k, {}).get("amount", ZERO)) for k in now.keys() | old.keys()),
        key=lambda x: -abs(x[1]),
    )
    moves = [m for m in moves if m[1]]
    drafts = Bill.objects.filter(org=org, status__in=["draft", "review", "returned"]).count()
    note = f" Hay {drafts} gastos sin aprobar que todavía no están en estas cifras." if drafts else ""
    text = f"Comparamos {start:%d/%m} a {today:%d/%m} con {before:%d/%m} a {until:%d/%m}. " + (
        "Lo que más cambió: "
        + "; ".join(f"{k} {'subió' if v > 0 else 'bajó'} {cop(abs(v))}" for k, v in moves[:4])
        + "."
        if moves
        else "No hay cambios registrados."
    )
    return {
        "text": text + note,
        "total": None,
        "filters": "Mismos días de los dos meses",
        "route": "/informes/pnl",
        "rows": [],
    }


def _cash(org):
    f = reports.forecast(org)
    low = min(f["weeks"], key=lambda w: w["closing"])
    text = f"En bancos hay {cop(f['opening'])}. En las próximas 13 semanas el punto más bajo es {cop(low['closing'])}, en la semana del {low['start']:%d/%m/%Y}."
    return {
        "text": text,
        "total": f["opening"],
        "filters": "Solo cobros y pagos con fecha",
        "route": "/informes/cash",
        "rows": [],
    }


def _difference(org):
    rows = [
        i
        for i in Invoice.objects.filter(org=org, posted=True, settled__gt=0).select_related("party")
        if i.expected_cash > 0
    ]
    text = f"{len(rows)} facturas recibieron un pago incompleto." if rows else "No hay facturas con pagos incompletos."
    return {
        "text": text,
        "total": sum((i.expected_cash for i in rows), ZERO),
        "filters": "Facturas con abonos y saldo por recibir",
        "route": "/dinero/por-cobrar",
        "rows": [{"label": str(i), "resource": "invoices", "id": str(i.pk), "amount": i.expected_cash} for i in rows],
    }


ANSWERS = {"receivable": _receivable, "payable": _payable, "margin": _margin, "cash": _cash, "difference": _difference}


def metrics(org):
    """Measured from local events. Without enough documents it says so instead of showing a percentage."""
    ev = FieldEvidence.objects.filter(document__org=org)
    read = ev.exclude(source="person").exclude(value="").values("document", "field").distinct().count()
    fixed = ev.filter(source="person").values("document", "field").distinct().count()
    docs = ev.values("document").distinct().count()
    enough = docs >= 20
    return {
        "documents": docs,
        "fields_read": read,
        "fields_corrected": fixed,
        "accuracy": f"{(1 - fixed / read) * 100:.1f}" if enough and read else None,
        "note": "Proporción de datos leídos que nadie corrigió."
        if enough
        else "Sin datos suficientes. Se necesitan al menos 20 documentos.",
        "time_saved": "Sin datos suficientes",
    }
