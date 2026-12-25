"""Tasks, today, alerts, automations, reports, exports, copies and the assistant."""

import csv
import io
import json
import zipfile
from datetime import date, timedelta
from pathlib import Path

from core.api import _URLS as URLS
from core.api import (
    BASE,
    RESOURCES,
    OrgView,
    Resource,
    command,
    find,
    plain,
    query,
    recent_login,
    register,
)
from core.errors import Conflict, DomainError, NotFound
from core.identity import audit_rows, event_data
from core.jobs import enqueue, handles
from core.models import Job, Organization, User, audit
from core.permissions import ROLES, can, capabilities, require
from django.conf import settings
from django.db import transaction
from django.http import FileResponse
from django.urls import path
from django.utils import timezone
from integrations import ADAPTERS
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from modules.files import storage
from modules.files.models import Document, StoredFile
from modules.finance.models import Bill, Expense, Invoice, PaymentIntent

from . import assistant, automation, backup, engine, exports, mcp, practice, reports
from .catalog import definitions
from .demo import DemoView, SparesView, catch_up
from .hosted_copy import HostedCopyView
from .models import Alert, AutomationLog, AutomationRule, TaskRun

register(
    Resource(
        "automations",
        AutomationRule,
        "Automatizaciones",
        "automatización",
        read="task.read",
        write="rule.write",
        fields="name trigger conditions action params approval_role on_error status number builtin",
        editable_fields="name trigger conditions action params approval_role on_error",
        list_fields="name trigger status",
        filters="status builtin",
        order="created_at",
        can_edit=lambda r: not r.builtin and r.status != "active",
        before_save=lambda r: automation.validate(r),
        after_save=lambda r, new: None,
        help="Reglas que preparan trabajo. Ninguna aprueba, paga ni envía por ti.",
    )
)
SEVERITY = {"blocked": 0, "review": 1, "missing": 2, "approval": 3, "ready": 4, "waiting": 5, "progress": 6}


def visible(ctx, d) -> bool:
    roles = set(ctx.membership.roles)
    return (
        d.role in roles
        or bool(roles & {"gerencia", "auditoria"})
        or (d.role == "administracion" and "tecnico" in roles)
    )


def finding_visible(caps, f) -> bool:
    res = RESOURCES.get(f.get("resource") or "")
    return res is None or res.read in caps


def card(ctx, run, d=None):
    d = d or definitions()[run.definition]
    findings = [f for f in run.findings if finding_visible(capabilities(ctx.membership), f)]
    return {
        "id": run.pk,
        "code": d.id,
        "title": d.title,
        "state": run.state,
        "state_label": run.get_state_display(),
        "period": engine.period_label(run.period),
        "due_date": run.due_date,
        "why": d.why,
        "found": f"Revisamos {run.examined} y {run.count} necesitan atención."
        if run.examined
        else "No hay registros para revisar.",
        "count": run.count,
        "examined": run.examined,
        "impact": run.impact,
        "findings": findings[:50],
        "evidence": d.evidence,
        "role": d.role,
        "role_label": ROLES[d.role],
        "route": d.route,
        "area": d.area,
        "guide": d.guide,
        "mode": d.mode,
        "kind": d.kind,
        "decision": run.decision,
        "decided_by": str(run.decided_by or ("Cauce" if run.auto else "")),
        "decided_at": run.decided_at,
        "last_checked": run.last_checked,
        "version": run.version,
        "assigned_to": str(run.assigned_to or ""),
        "next": "Cuando no quede nada pendiente, se cierra sola."
        if d.mode == "A" or d.cadence in ("open", "week")
        else "Cuando termines, escribe tu conclusión y queda guardada con tu nombre.",
        "can_resolve": can(ctx.membership, "task.resolve"),
    }


def order(run):
    return (run.due_date or date.max, SEVERITY.get(run.state, 9), -float(run.impact or 0), run.definition)


@query("tasks", cap="task.read", summary="Trabajo pendiente con su explicación", params=("scope", "state", "area", "q"))
def tasks(ctx, request):
    if settings.DEMO:  # there is no worker, so opening the list does what the company has waiting
        catch_up(ctx.org)
    p = request.query_params
    qs = TaskRun.objects.filter(org=ctx.org).select_related("decided_by", "assigned_to")
    qs = (
        qs.filter(state=p["state"])
        if p.get("state")
        else qs
        if p.get("scope") == "all"
        else qs.filter(state__in=engine.OPEN)
    )
    defs, rows = definitions(), []
    for run in sorted(qs, key=order):
        d = defs[run.definition]
        if (
            not visible(ctx, d)
            or (p.get("area") and d.area != p["area"])
            or (p.get("q") and p["q"].lower() not in f"{d.title} {d.id}".lower())
        ):
            continue
        rows.append(card(ctx, run, d))
    return {
        "count": len(rows),
        "results": rows,
        "updated_at": ctx.org.policies.get("tasks_at"),
        "to_confirm": len(engine.to_confirm(ctx.org)),
    }


@query("tasks/<uuid:pk>", cap="task.read", summary="Una tarea con todos sus hallazgos")
def task(ctx, request, pk):
    run = TaskRun.objects.filter(org=ctx.org, pk=pk).first()
    if run is None or not visible(ctx, definitions()[run.definition]):
        raise NotFound()
    return card(ctx, run)


@query("tasks/to-confirm", cap="task.read", summary="Tareas por confirmar si aplican")
def tasks_confirm(ctx, request):
    out = {}
    for d in engine.to_confirm(ctx.org):
        out.setdefault(d.gate, {"gate": d.gate, "route": d.route, "tasks": []})["tasks"].append(
            {"id": d.id, "title": d.title, "kind": d.kind}
        )
    return {"results": list(out.values())}


class MoveIn(serializers.Serializer):
    version = serializers.IntegerField()
    state = serializers.ChoiceField(["progress", "waiting", "blocked", "resolved", "not_applicable", "review"])
    decision = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    accept_findings = serializers.BooleanField(default=False)


@command(
    "tasks/<uuid:pk>/resolve",
    cap="task.resolve",
    body=MoveIn,
    summary="Cambiar el estado de una tarea con su conclusión",
    financial=False,
)
def task_move(ctx, _, data, pk=None):
    run = TaskRun.objects.filter(org=ctx.org, pk=pk).first()
    if run is None or not visible(ctx, definitions()[run.definition]):
        raise NotFound()
    if run.version != data["version"]:
        raise Conflict("version_conflict", "Esta tarea cambió desde que la abriste.", current_version=run.version)
    return card(ctx, engine.move(run, data["state"], data["decision"], data["accept_findings"]))


class NotApplicableIn(serializers.Serializer):
    code = serializers.CharField(max_length=8)
    reason = serializers.CharField(min_length=5)


@command(
    "tasks/not-applicable",
    cap="tax.verify",
    body=NotApplicableIn,
    summary="Decidir que una tarea por confirmar no aplica",
    financial=False,
)
def task_skip(ctx, _, data):
    if data["code"] not in definitions():
        raise NotFound()
    run = TaskRun.objects.create(
        org=ctx.org,
        definition=data["code"],
        definition_version="1",
        period="vigente",
        state="not_applicable",
        decision=data["reason"],
        decided_by=ctx.user,
        decided_at=timezone.now(),
    )
    return {"id": run.pk}


@command("tasks/refresh", cap="task.read", summary="Volver a revisar los datos ahora", financial=False)
def task_refresh(ctx, _, data):
    automation.daily(ctx.org)
    return engine.refresh(ctx.org)


@handles("*")
def recheck(job):
    """Any business event schedules one recheck; bursts collapse into the same minute."""
    if job.kind == "tasks.refresh":
        return engine.refresh(job.org)
    minute = timezone.now() + timedelta(seconds=5)
    enqueue(job.org, "tasks.refresh", f"{minute:%Y%m%d%H%M%S}"[:-1], run_after=minute)
    return None


_ticked: dict = {}


_copied = None


def tick():
    """Calendar events: once per company and day, including days when the computer was off."""
    global _copied
    today = date.today()
    if _copied != today:
        _copied = today
        backup.run_due()
    for org in Organization.objects.all():
        tick_company(org, today)


def tick_company(org, today):
    if _ticked.get(org.pk) != today:
        automation.daily(org, today)
        enqueue(org, "tasks.refresh", f"day-{today}")
        _ticked[org.pk] = today


# --- Today ---------------------------------------------------------------------------------------------------------
@query("today", cap="task.read", summary="Lo primero que conviene mirar hoy")
def today_view(ctx, request):
    caps, org = capabilities(ctx.membership), ctx.org
    items = []

    def add(cap, title, detail, route, action, amount=None, due=None, rank=5):
        if cap in caps:
            items.append(
                {
                    "title": title,
                    "detail": detail,
                    "route": route,
                    "action": action,
                    "amount": amount,
                    "due_date": due,
                    "rank": rank,
                }
            )

    for d in Document.objects.filter(org=org, status__in=["review", "conflict", "compare"]).order_by("created_at")[:20]:
        text = {
            "compare": "Se parece a una factura que ya registraste.",
            "conflict": "Los soportes no dicen lo mismo.",
        }.get(d.status, "Falta revisar los datos leídos.")
        add(
            "document.review",
            str(d),
            text,
            f"/documentos/{d.pk}",
            "Revisar",
            d.total,
            d.due_date,
            1 if d.status != "review" else 3,
        )
    for b in Bill.objects.filter(org=org, status="review").select_related("supplier"):
        if b.submitted_by_id != ctx.user.pk:
            add(
                "bill.post",
                f"Gasto por aprobar: {b}",
                "Compara los datos con el soporte y decide.",
                f"/dinero/gastos/{b.pk}",
                "Revisar",
                b.total,
                b.due_date,
                2,
            )
    for b in Bill.objects.filter(org=org, status__in=["draft", "returned"]).select_related("supplier"):
        add(
            "bill.write",
            f"Gasto sin terminar: {b}",
            b.review_note or "Está en borrador.",
            f"/dinero/gastos/{b.pk}",
            "Continuar",
            b.total,
            b.due_date,
            3,
        )
    for x in Expense.objects.filter(org=org, status="review"):
        if x.created_by_id != ctx.user.pk:
            add(
                "expense.approve",
                f"Gasto menor por aprobar: {x}",
                "Revisa el soporte.",
                f"/r/expenses/{x.pk}",
                "Revisar",
                x.amount,
                x.date,
                3,
            )
    for x in PaymentIntent.objects.filter(org=org, status="prepared").select_related("party"):
        if x.prepared_by_id != ctx.user.pk:
            add(
                "payment.approve",
                f"Pago por aprobar: {x}",
                "Revisa a quién se le paga, el valor y la cuenta.",
                f"/dinero/pagos/{x.pk}",
                "Revisar",
                x.amount,
                None,
                2,
            )
    for x in PaymentIntent.objects.filter(org=org, status="unknown").select_related("party"):
        add(
            "payment.read",
            f"Pago sin confirmar: {x}",
            "No lo repitas. Primero comprueba si el banco lo recibió.",
            f"/dinero/pagos/{x.pk}",
            "Consultar estado",
            x.amount,
            None,
            0,
        )
    for i in Invoice.objects.filter(org=org, posted=True, due_date__lt=date.today()).select_related("party"):
        if i.expected_cash > 0:
            add(
                "invoice.read",
                f"Cobro vencido: {i}",
                i.next_action or "Acuerda una fecha de pago con el cliente.",
                f"/dinero/por-cobrar/{i.pk}",
                "Ver cobro",
                i.expected_cash,
                i.due_date,
                2,
            )
    for a in alerts_for(ctx)[:20]:
        res = next((r for r in RESOURCES.values() if r.model._meta.label_lower == a.model), None)
        if res:
            add(
                res.read,
                a.title,
                "Lo encontró una automatización.",
                route_of(res.name, a.object_id),
                "Revisar",
                None,
                None,
                4,
            )
    items.sort(key=lambda x: (x["rank"], x["due_date"] or date.max, -float(x["amount"] or 0)))
    out = {"items": items[:30], "count": len(items), "next": items[0] if items else None, "date": date.today()}
    if "bank.read" in caps:
        rep = reports.forecast(org)
        weeks = rep["weeks"]
        out["cash"] = {
            "available": rep["opening"],
            "at": date.today(),
            "weeks": [{"start": w["start"], "balance": w["closing"], "in": w["in"], "out": w["out"]} for w in weeks],
        }
    if "invoice.read" in caps:
        inv = [i for i in Invoice.objects.filter(org=org, posted=True) if i.balance > 0]
        out["receivable"] = {"amount": sum((i.balance for i in inv), reports.ZERO), "count": len(inv)}
    if "bill.read" in caps:
        bills = [b for b in Bill.objects.filter(org=org, status="posted") if b.balance > 0]
        out["payable"] = {"amount": sum((b.balance for b in bills), reports.ZERO), "count": len(bills)}
    if can(ctx.membership, "member.write"):
        last = backup.last_backup()
        out["backup"] = {"at": last["at"] if last else None, "same_disk": last and last["same_disk"]}
    out["setup"] = setup_steps(ctx)
    return out


ROUTES = {
    "documents": "/documentos/",
    "bills": "/dinero/gastos/",
    "invoices": "/dinero/por-cobrar/",
    "payments": "/dinero/pagos/",
    "projects": "/trabajo/proyectos/",
    "claims": "/trabajo/actas/",
    "lab-orders": "/trabajo/ordenes/",
    "offers": "/trabajo/ofertas/",
    "lab-quotes": "/trabajo/cotizaciones/",
    "bank-lines": "/dinero/bancos/",
}


def route_of(resource, pk):
    return f"{ROUTES.get(resource, f'/r/{resource}/')}{pk}"


def setup_steps(ctx):
    """Progressive checklist, computed from data; it disappears when everything is done."""
    from modules.finance.models import BankAccount

    org = ctx.org
    if org.practice or not can(ctx.membership, "org.write"):
        return []
    steps = [
        ("Completa los datos de tu empresa", bool(org.nit and org.municipality), "/ajustes/empresa"),
        ("Confirma tus responsabilidades fiscales", org.fiscal("vat") != "unknown", "/ajustes/empresa"),
        ("Agrega tus cuentas de banco", BankAccount.objects.filter(org=org).exists(), "/r/bank-accounts"),
        ("Invita a quien revisará tu trabajo", org.memberships.filter(active=True).count() > 1, "/ajustes/personas"),
    ]
    if not settings.DEMO:
        steps.append(("Haz tu primera copia de seguridad", backup.last_backup() is not None, "/ajustes/copias"))
    return [] if all(s[1] for s in steps) else [{"title": t, "done": done, "route": r} for t, done, r in steps]


# --- Alerts --------------------------------------------------------------------------------------------------------
def alerts_for(ctx):
    roles = set(ctx.membership.roles)
    everything = bool(roles & {"gerencia"})
    caps = capabilities(ctx.membership)
    readable = {r.model._meta.label_lower for r in RESOURCES.values() if r.read in caps}
    return [
        a
        for a in Alert.objects.filter(org=ctx.org, done=False).order_by("-created_at")
        if a.model in readable and (everything or not a.role or a.role in roles)
    ]


@query("alerts", cap="task.read", summary="Excepciones de las automatizaciones")
def alerts(ctx, request):
    out = []
    for a in alerts_for(ctx):
        res = next((r for r in RESOURCES.values() if r.model._meta.label_lower == a.model), None)
        out.append(
            {
                "id": a.pk,
                "title": a.title,
                "at": a.created_at,
                "route": route_of(res.name, a.object_id),
                "role": ROLES.get(a.role, ""),
            }
        )
    return {"results": out}


class DoneIn(serializers.Serializer):
    note = serializers.CharField(max_length=300, min_length=3)


@command(
    "alerts/<uuid:pk>/done",
    cap="task.resolve",
    body=DoneIn,
    summary="Marcar una excepción como atendida",
    financial=False,
)
def alert_done(ctx, _, data, pk=None):
    a = next((x for x in alerts_for(ctx) if x.pk == pk), None)
    if a is None:
        raise NotFound()
    a.done, a.note = True, data["note"]
    a.save()
    return {"id": a.pk}


# --- Automations ---------------------------------------------------------------------------------------------------
@query("automation-catalog", cap="task.read", summary="Eventos, condiciones y acciones permitidas")
def automation_catalog(ctx, request):
    return automation.catalog()


class RuleIn(serializers.Serializer):
    name = serializers.CharField(max_length=160)
    trigger = serializers.CharField(max_length=40)
    conditions = serializers.ListField(child=serializers.DictField(), max_length=10, default=list)
    action = serializers.CharField(max_length=40)
    params = serializers.DictField(default=dict)


@command(
    "automation-preview", cap="rule.write", body=RuleIn, summary="Ver a cuántos registros afectaría", financial=False
)
def automation_preview(ctx, _, data):
    return automation.simulate(AutomationRule(org=ctx.org, **data))


@command(
    "automations/<uuid:pk>/activate", cap="rule.write", on="automations", summary="Activar una regla", financial=False
)
def automation_activate(ctx, rule, data):
    return automation.activate(rule)


@command(
    "automations/<uuid:pk>/pause",
    cap="rule.write",
    on="automations",
    summary="Pausar sin perder eventos",
    financial=False,
)
def automation_pause(ctx, rule, data):
    rule.status = "paused"
    rule.save()
    return rule


@query("automation-logs", cap="task.read", summary="Historial de automatizaciones", params=("rule", "state", "page"))
def automation_logs(ctx, request):
    p = request.query_params
    qs = AutomationLog.objects.filter(rule__org=ctx.org).select_related("rule").order_by("-at", "-id")
    qs = qs.filter(rule=p["rule"]) if p.get("rule") else qs
    qs = qs.filter(state=p["state"]) if p.get("state") else qs
    caps = capabilities(ctx.membership)
    readable = [r.model._meta.label_lower for r in RESOURCES.values() if r.read in caps]
    qs = qs.filter(model__in=readable)
    page = max(1, int(p.get("page") or 1))
    names = {r.model._meta.label_lower: r.name for r in reversed(RESOURCES.values())}
    return {
        "count": qs.count(),
        "page": page,
        "page_size": 50,
        "results": [
            {
                "id": x.pk,
                "at": x.at,
                "rule": x.rule.name,
                "rule_id": x.rule_id,
                "number": x.rule_number,
                "event": automation.TRIGGERS[x.event][0],
                "label": x.label,
                "state": x.state,
                "result": x.result,
                "data": x.data,
                "route": route_of(names[x.model], x.object_id),
                "needs_approval": bool(x.rule.approval_role and x.state == "held" and x.rule.status == "active"),
            }
            for x in qs[(page - 1) * 50 : page * 50]
        ],
    }


@command(
    "automation-logs/<int:pk>/retry", cap="rule.write", summary="Reintentar sin repetir el efecto", financial=False
)
def automation_retry(ctx, _, data, pk=None):
    log = AutomationLog.objects.filter(rule__org=ctx.org, pk=pk).select_related("rule").first()
    if log is None:
        raise NotFound()
    log = automation.retry(log)
    return {"state": log.state, "result": log.result}


@command(
    "automation-logs/<int:pk>/approve", cap="task.resolve", summary="Aprobar una acción en espera", financial=False
)
def automation_approve(ctx, _, data, pk=None):
    log = AutomationLog.objects.filter(rule__org=ctx.org, pk=pk).select_related("rule").first()
    if log is None:
        raise NotFound()
    log = automation.retry(log, approved=True)
    return {"state": log.state, "result": log.result}


@query("documents/<uuid:pk>/suggestions", cap="document.read", summary="Sugerencias con su evidencia")
def suggestions(ctx, request, pk):
    doc = find("documents", ctx, pk)
    past = automation.history(doc)
    rows = []

    def add(field, obj, evidence, source):
        if obj:
            rows.append(
                {
                    "field": field,
                    "value": str(obj.pk),
                    "label": str(obj),
                    "source_ref": source,
                    "evidence": evidence,
                    "confidence": "media",
                    "reason": evidence,
                    "requires_review": True,
                }
            )

    add("project", doc.suggested_project, doc.suggestion_reason, f"documents/{doc.pk}")
    for key in ("account", "cost_center"):
        add(key, past[f"{key}_obj"], " ".join(past["evidence"]), "bills")
    return {"results": rows, "notes": past["notes"], "history": past["count"]}


# --- Reports and exports -------------------------------------------------------------------------------------------
@query("reports", cap="report.read", summary="Informes disponibles para esta persona")
def report_list(ctx, request):
    return {
        "results": [
            {"key": k, "title": r["title"], "explain": r["explain"], "params": r["params"]}
            for k, r in reports.REPORTS.items()
            if can(ctx.membership, r["cap"])
        ]
    }


def _report(ctx, key):
    if key not in reports.REPORTS:
        raise NotFound()
    require(ctx.membership, reports.REPORTS[key]["cap"])
    if key == "projects":
        require(ctx.membership, "project.all")


@query(
    "reports/<str:key>",
    cap="report.read",
    summary="Informe calculado con los registros",
    params=("since", "until", "account", "delay", "format"),
)
def report_view(ctx, request, key):
    _report(ctx, key)
    data = reports.build(ctx.org, key, request.query_params)
    if fmt := request.query_params.get("format"):
        require(ctx.membership, "report.export")
        if fmt not in exports.MIMES:
            raise DomainError("bad_format", "Elige CSV, Excel o PDF.", status=400)
        return exports.export_report(ctx.org, data, fmt)
    return data


@query(
    "reports/<str:key>/drilldown",
    cap="report.read",
    summary="Los registros que suman una cifra",
    params=("since", "until", "account", "party", "project", "order", "field", "bucket", "group"),
)
def report_drill(ctx, request, key):
    _report(ctx, key)
    return reports.drilldown(ctx.org, key, request.query_params)


@query("pdf/<str:resource>/<uuid:pk>", cap="task.read", summary="Documento de negocio en PDF")
def document_pdf(ctx, request, resource, pk):
    if resource not in exports.DOCUMENTS:
        raise NotFound()
    obj = find(resource, ctx, pk)
    if resource == "payslips" and not can(ctx.membership, "payroll.export"):
        require(ctx.membership, "payroll.export")
    title, blocks = exports.DOCUMENTS[resource](obj)
    audit("document.pdf", obj)
    return exports.respond(
        exports.to_pdf(ctx.org, title, blocks), f"{resource}-{str(pk)[:8]}.pdf", exports.MIMES["pdf"]
    )


@query("labels/<uuid:pk>", cap="lab.read", summary="Etiquetas de las muestras de una orden")
def labels(ctx, request, pk):
    rows = list(find("lab-orders", ctx, pk).samples.order_by("code"))
    if not rows:
        raise DomainError("no_samples", "Esta orden no tiene muestras.")
    return exports.respond(exports.label_pdf(rows), "etiquetas.pdf", exports.MIMES["pdf"])


@query(
    "certificates/suppliers/<uuid:pk>/pdf",
    cap="tax.read",
    summary="Borrador del certificado de un proveedor",
    params=("since", "until"),
)
def certificate(ctx, request, pk):
    from modules.compliance.services import withholding_certificates

    p = request.query_params
    until = date.fromisoformat(p["until"]) if p.get("until") else date.today()
    since = date.fromisoformat(p["since"]) if p.get("since") else date(until.year, 1, 1)
    row = next((r for r in withholding_certificates(ctx.org, since, until) if str(r["party"]) == str(pk)), None)
    if row is None:
        raise NotFound()
    title, blocks = exports.certificate_pdf(ctx.org, row, since, until)
    return exports.respond(exports.to_pdf(ctx.org, title, blocks), "certificado-retenciones.pdf", exports.MIMES["pdf"])


@query(
    "export/resource/<str:key>", cap="report.export", summary="Exportar una lista autorizada", params=("format", "q")
)
def export_resource(ctx, request, key):
    from core.api import apply_filters
    from core.identity import describe_field

    if key not in RESOURCES:
        raise NotFound()
    res = RESOURCES[key]
    require(ctx.membership, res.read)
    fmt = request.query_params.get("format", "csv")
    if fmt not in ("csv", "xlsx"):
        raise DomainError("bad_format", "Elige CSV o Excel.", status=400)
    params = {k: v for k, v in request.query_params.items() if k != "format"}
    fields = {f.name: f for f in res.model._meta.concrete_fields}
    names = [n for n in res.fields.split() if n in fields and describe_field(fields[n], set())["type"] != "json"]
    kinds = {n: describe_field(fields[n], set()) for n in names}
    columns = [
        {"key": n, "label": kinds[n]["label"], "type": "money" if kinds[n]["type"] == "money" else "text"}
        for n in names
    ]
    rows = []
    for obj in apply_filters(res, res.queryset(ctx.org, ctx.membership), params).order_by("created_at")[:50_000]:
        row = {}
        for n in names:
            labels_ = dict(fields[n].choices or [])
            v = getattr(obj, n)
            row[n] = labels_.get(v, v) if v is not None else None
            if not isinstance(row[n], int | str | date | type(None)) and kinds[n]["type"] != "money":
                row[n] = str(row[n])
        rows.append(row)
    audit("report.export", None, resource=key, format=fmt, rows=len(rows))
    body = exports.to_csv(columns, rows) if fmt == "csv" else exports.to_xlsx(res.label, columns, rows)
    return exports.respond(body, f"{key}.{fmt}", exports.MIMES[fmt])


@query("export/audit", cap="audit.read", summary="Exportar el historial", params=("since", "until", "operation"))
def export_audit(ctx, request):
    require(ctx.membership, "report.export")
    keys = (
        "at",
        "actor",
        "role",
        "operation",
        "object_type",
        "object_id",
        "version",
        "reason",
        "origin",
        "correlation_id",
    )
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(keys)
    for e in audit_rows(ctx.org, request.query_params).iterator():
        row = event_data(e)
        w.writerow([exports.as_text(row[k]) for k in keys])
    audit("audit.export", None)
    return exports.respond(("\ufeff" + buf.getvalue()).encode(), "historial.csv", exports.MIMES["csv"])


class FullExport(OrgView):
    """Everything the company owns, in open formats: JSON records plus the original files."""

    def post(self, request, org_id):
        require(self.ctx.membership, "member.write")
        require(self.ctx.membership, "report.export")
        recent_login(request, self.ctx.org)
        org, buf = self.ctx.org, io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            counts = {}
            for res in RESOURCES.values():
                if not can(self.ctx.membership, res.read):
                    continue
                rows = [res.render(o) for o in res.model.objects.filter(org=org).order_by("created_at")]
                counts[res.name] = len(rows)
                z.writestr(f"registros/{res.name}.json", json.dumps(plain(rows), ensure_ascii=False, indent=1))
            for f in StoredFile.objects.filter(org=org):
                z.writestr(f"archivos/{f.sha256[:12]}-{Path(f.name).name}", storage.read(f))
            z.writestr(
                "LEEME.txt",
                f"Exportación de {org.name}. {timezone.now():%d/%m/%Y %H:%M}. Registros por tipo: {json.dumps(counts)}\n",
            )
        audit("company.export", None, records=sum(counts.values()))
        return exports.respond(buf.getvalue(), "cauce-exportacion.zip", "application/zip")


@query("integrations", cap="task.read", summary="Conexiones externas y lo que cada una puede hacer")
def integrations(ctx, request):
    return {"results": [a.describe() for a in ADAPTERS.values()], "paused": backup.outputs_paused()}


@query("system/jobs", cap="task.read", summary="Cola de trabajo en segundo plano")
def jobs(ctx, request):
    qs = Job.objects.filter(org=ctx.org)
    bad = qs.filter(state="failed").order_by("-created_at")[:20]
    return {
        "queued": qs.filter(state="queued").count(),
        "failed": [
            {"id": j.pk, "kind": j.kind, "error": j.error, "at": j.created_at, "attempts": j.attempts} for j in bad
        ],
    }


@command("system/jobs/<int:pk>/retry", cap="rule.write", summary="Reintentar un trabajo que falló", financial=False)
def job_retry(ctx, _, data, pk=None):
    n = Job.objects.filter(org=ctx.org, pk=pk, state="failed").update(
        state="queued", attempts=0, run_after=timezone.now(), error=""
    )
    if not n:
        raise NotFound()
    return {"id": pk}


# --- Practice ------------------------------------------------------------------------------------------------------
class PracticeReset(OrgView):
    def post(self, request, org_id):
        if not self.ctx.org.practice:
            raise DomainError("not_practice", "Solo se puede reiniciar la práctica.", status=403)
        with transaction.atomic():
            org = practice.reset(User.objects.get(pk=request.user.pk))
        request.session["persona"] = org.policies["default_persona"]
        return Response({"id": str(org.pk)})


@query("practice/files", cap="document.read", summary="Archivos de ejemplo para practicar")
def practice_files(ctx, request):
    if not ctx.org.practice:
        raise NotFound()
    return {"results": [{"key": k, "name": v[0], "explain": v[1]} for k, v in practice.sample_files().items()]}


@query("practice/files/<str:key>", cap="document.read", summary="Descargar un archivo de ejemplo")
def practice_file(ctx, request, key):
    files = practice.sample_files()
    if not ctx.org.practice or key not in files:
        raise NotFound()
    return exports.respond(files[key][2], files[key][0], "application/octet-stream")


# --- Assistant -----------------------------------------------------------------------------------------------------
class AskIn(serializers.Serializer):
    question = serializers.CharField(max_length=500)


@command(
    "assistant",
    cap="task.read",
    body=AskIn,
    summary="Pregunta respondida con cifras calculadas por el sistema",
    financial=False,
)
def ask(ctx, _, data):
    return assistant.answer(ctx, data["question"])


@query("assistant/metrics", cap="report.read", summary="Mediciones locales de la lectura de documentos")
def assistant_metrics(ctx, request):
    return assistant.metrics(ctx.org)


# --- Copies (whole installation) -----------------------------------------------------------------------------------
class InstallationView(APIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        user = request.user
        if settings.DEMO:  # a copy holds everybody's companies; on the hosted service the operator makes them
            raise DomainError("forbidden", "Las copias del servicio las hace quien lo administra.", status=403)
        if not (
            user.is_superuser
            or any(
                can(m, "backup.run")
                for m in user.memberships.filter(active=True, org__mode="real").prefetch_related("grants")
            )
        ):
            raise DomainError("forbidden", "Las copias las administra la cuenta principal.", status=403)


class BackupIn(serializers.Serializer):
    password = serializers.CharField(max_length=200)
    folder = serializers.CharField(max_length=500, required=False, allow_blank=True)


class BackupsView(InstallationView):
    def get(self, request):
        return Response(
            plain(
                {
                    "results": [{**r, "name": Path(r["path"]).name} for r in backup.listing()],
                    "folder": str(backup.folder()),
                    "paused": backup.outputs_paused(),
                    "schedule": backup.planned(),
                }
            )
        )

    def post(self, request):
        data = BackupIn(data=request.data)
        data.is_valid(raise_exception=True)
        out = backup.create(data.validated_data["password"], data.validated_data.get("folder", ""))
        audit("backup.create", None)
        for org in Organization.objects.all():
            enqueue(org, "tasks.refresh", f"backup-{out['at']}")
        return Response(plain(out), status=201)


class ScheduleIn(serializers.Serializer):
    days = serializers.ChoiceField([0, 1, 7])
    password = serializers.CharField(max_length=200, required=False, allow_blank=True)
    folder = serializers.CharField(max_length=500, required=False, allow_blank=True)


class ScheduleView(InstallationView):
    def post(self, request):
        recent_login(request)
        data = ScheduleIn(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        backup.schedule(d["days"], d.get("password", ""), d.get("folder", ""))
        audit("backup.schedule", None, days=d["days"])
        return Response({"schedule": backup.planned()})


class RestoreIn(serializers.Serializer):
    password = serializers.CharField(max_length=200)
    name = serializers.CharField(max_length=200, required=False)
    file = serializers.FileField(required=False)
    only_check = serializers.BooleanField(default=False)


class RestoreView(InstallationView):
    def post(self, request):
        recent_login(request)
        data = RestoreIn(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        uploaded = None
        if d.get("file"):
            uploaded = settings.DATA_DIR / "tmp" / "subida.cauce"
            with uploaded.open("wb") as out:
                for chunk in d["file"].chunks():
                    out.write(chunk)
            source = uploaded
        else:
            known = {Path(r["path"]).name: Path(r["path"]) for r in backup.listing()}
            source = known.get(d.get("name", ""))
        if source is None or not source.exists():
            raise DomainError(
                "copy_missing", "Esa copia ya no está en su carpeta.", next_action="Elige el archivo de la copia."
            )
        try:
            if d["only_check"]:
                return Response(plain(backup.verify(source, d["password"])))
            return Response(plain({**backup.restore(source, d["password"]), "restored": True}))
        finally:
            if uploaded:
                uploaded.unlink(missing_ok=True)


class BackupFile(InstallationView):
    def get(self, request, name):
        found = next((Path(r["path"]) for r in backup.listing() if Path(r["path"]).name == name), None)
        if found is None or not found.exists():
            raise NotFound()
        return FileResponse(found.open("rb"), as_attachment=True, filename=name)


class ResumeView(InstallationView):
    def post(self, request):
        recent_login(request)
        backup.resume_outputs()
        audit("outputs.resume", None)
        return Response({"paused": False})


class DiagnosticsView(InstallationView):
    def get(self, request):
        from .diagnostics import collect

        return Response(plain(collect()))


URLS += [
    path(f"{BASE}export/everything", FullExport.as_view()),
    path(f"{BASE}practice/restart", PracticeReset.as_view()),
]
PUBLIC = [
    path("backups", BackupsView.as_view()),
    path("backups/restore", RestoreView.as_view()),
    path("backups/schedule", ScheduleView.as_view()),
    path("backups/resume", ResumeView.as_view()),
    path("backups/file/<str:name>", BackupFile.as_view()),
    path("diagnostics", DiagnosticsView.as_view()),
    path("session/demo", DemoView.as_view()),
    path("session/demo/spares", SparesView.as_view()),
    path("session/demo/copy", HostedCopyView.as_view()),
    path("connections", mcp.ConnectionsView.as_view()),
    path("connections/request", mcp.RequestView.as_view()),
    path("connections/<uuid:pk>", mcp.ConnectionView.as_view()),
]
