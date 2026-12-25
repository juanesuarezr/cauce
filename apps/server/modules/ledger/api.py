from datetime import date

from core.api import Money, Reason, Resource, command, find, query, ref, register
from core.context import current
from core.errors import Conflict
from core.jobs import emit
from core.models import CostCenter, Site
from core.money import ZERO
from rest_framework import serializers

from modules.finance.models import Party
from modules.projects.models import Project

from . import services
from .models import Account, Accrual, JournalEntry, Period

register(
    Resource(
        "cost-centers",
        CostCenter,
        "Centros de costo",
        "centro de costo",
        read="report.read",
        write="org.write",
        fields="code name line active",
        order="code",
        section="settings",
    )
)
register(
    Resource(
        "sites",
        Site,
        "Sedes",
        "sede",
        read="report.read",
        write="org.write",
        section="settings",
        fields="name municipality address local_registry active",
        order="name",
    )
)


def _account_guard(acc):
    if not acc._state.adding:
        old = Account.objects.get(pk=acc.pk)
        if (old.kind != acc.kind or old.code != acc.code) and acc.journalline_set.exists():
            raise Conflict(
                "account_in_use", "Esta cuenta ya tiene movimientos. Puedes cambiar su nombre o desactivarla."
            )


register(
    Resource(
        "accounts",
        Account,
        "Plan de cuentas",
        "cuenta",
        read="report.read",
        write="ledger.write",
        order="code",
        fields="code name kind semantic requires_project requires_party active",
        filters="kind semantic",
        before_save=_account_guard,
        section="books",
    )
)
register(
    Resource(
        "periods",
        Period,
        "Meses contables",
        "mes",
        read="report.read",
        fields="year month status steps",
        order="-year",
        section="books",
    )
)
register(
    Resource(
        "accruals",
        Accrual,
        "Costos sin factura",
        "costo sin factura",
        read="bill.read",
        write="bill.post",
        section="books",
        fields="party project order date amount reason status",
        editable_fields="party project order date amount reason",
        can_edit=lambda a: False,
        after_save=lambda a, created: _accrue(a, created),
    )
)


def _accrue(accrual, created):
    if created:
        services.accrue(accrual)
        if accrual.order:
            from modules.lab.services import add_cost

            add_cost(accrual.order, "third", f"Estimado: {accrual.reason}", accrual.amount, accrual, accrual.date)
        emit("accrual.created", accrual)


def _lines(entry):
    return [
        {
            "account": f"{x.account.code} · {x.account.name}",
            "debit": f"{x.debit:.2f}",
            "credit": f"{x.credit:.2f}",
            "party": str(x.party or ""),
            "project": str(x.project or ""),
            "project_id": str(x.project_id or ""),
            "memo": x.memo,
            "order": str(x.order or ""),
        }
        for x in entry.lines.select_related("account", "party", "project", "order").order_by("id")
    ]


def _source(entry):
    from core.api import by_model

    res = by_model(entry.source_model)
    return {"resource": res.name, "id": str(entry.source_id)} if res and entry.source_id else None


def _reversal(entry):
    r = JournalEntry.objects.filter(reversal_of=entry).first()
    return {"id": str(r.pk), "number": r.number} if r else None


register(
    Resource(
        "entries",
        JournalEntry,
        "Asientos contables",
        "asiento",
        read="ledger.read",
        section="books",
        order="-date",
        fields="number date memo period purpose rule_version approved_by reversal_of created_by",
        filters="source_id period",
        extra={"lines": _lines, "source": _source, "reversed_by": _reversal},
    )
)


@query("entries/for/<str:key>/<uuid:pk>", cap="report.read", summary="Asientos que produjo un registro")
def entries_for(ctx, request, key, pk):
    from core.api import RESOURCES

    obj = find(key, ctx, pk)
    ids = [obj.pk]
    for name in ("settlement_lines",):
        if hasattr(obj, name):
            ids += list(getattr(obj, name).values_list("settlement_id", flat=True))
    rows = JournalEntry.objects.filter(org=ctx.org, source_id__in=ids).order_by("date", "number")
    more = JournalEntry.objects.filter(org=ctx.org, reversal_of__in=rows)
    return {"results": [RESOURCES["entries"].render(e) for e in [*rows, *more]]}


class LineIn(serializers.Serializer):
    account = ref(Account)
    debit = Money(default=ZERO)
    credit = Money(default=ZERO)
    party = ref(Party, False)
    project = ref(Project, False)
    cost_center = ref(CostCenter, False)
    memo = serializers.CharField(max_length=200, required=False, allow_blank=True)


class EntryIn(serializers.Serializer):
    date = serializers.DateField()
    memo = serializers.CharField(max_length=300)
    lines = LineIn(many=True)
    reason = serializers.CharField(min_length=5)


@command("ledger/entries", cap="ledger.write", body=EntryIn, summary="Registrar un ajuste contable")
def manual_entry(ctx, _, data):
    lines = [services.Line(**{k: v for k, v in x.items()}) for x in data["lines"]]
    return services.post(ctx.org, data["date"], data["memo"], lines, purpose="manual")


class ReverseIn(Reason):
    date = serializers.DateField(required=False)


@command(
    "ledger/entries/<uuid:pk>/reverse",
    cap="ledger.reverse",
    body=ReverseIn,
    on="entries",
    summary="Reversar con un asiento enlazado",
)
def reverse(ctx, entry, data):
    if entry.source_id:
        raise Conflict(
            "has_source",
            "Este asiento viene de otro registro. Corrige ese registro para que ambos queden iguales.",
            next_action="Abrir el registro de origen",
            existing=_source(entry),
        )
    return services.reverse(entry, data.get("date") or date.today(), data["reason"])


@command(
    "periods/open",
    cap="ledger.write",
    body=type("OpenIn", (serializers.Serializer,), {"date": serializers.DateField()}),
    summary="Preparar un mes",
)
def open_period(ctx, _, data):
    return services.period_for(ctx.org, data["date"])


@query("periods/<uuid:pk>/preflight", cap="report.read", summary="Pendientes y bloqueos del cierre")
def preflight(ctx, request, pk):
    from modules.work.detectors import preflight as run

    period = find("periods", ctx, pk)
    return {
        "period": {"id": str(period.pk), "label": str(period), "status": period.status, "version": period.version},
        "steps": [{"key": k, "title": t, "responsible": r, "done": period.steps.get(k)} for k, t, r in services.STEPS],
        "checks": run(period),
        "snapshots": [
            {"number": s.number, "at": s.at.isoformat(), "by": str(s.by), "digest": s.digest[:12]}
            for s in period.snapshots.order_by("number")
        ],
    }


@query(
    "periods/<uuid:pk>/snapshot",
    cap="report.read",
    summary="Informe aprobado frente a los libros de hoy",
    params=("number",),
)
def snapshot(ctx, request, pk):
    period = find("periods", ctx, pk)
    snaps = period.snapshots.order_by("-number")
    snap = (
        snaps.filter(number=request.query_params["number"]).first()
        if request.query_params.get("number")
        else snaps.first()
    )
    if snap is None:
        raise Conflict("not_closed", "Este mes todavía no se ha cerrado.")
    _, end = services.month_range(period)
    now = {r["code"]: r for r in services.trial_balance(ctx.org, end)}
    then = {r["code"]: r for r in snap.data["trial_balance"]}
    from decimal import Decimal

    diffs = [
        {
            "code": c,
            "name": (now.get(c) or then.get(c))["name"],
            "approved": then.get(c, {}).get("balance", "0.00"),
            "current": now.get(c, {}).get("balance", ZERO),
        }
        for c in sorted(now.keys() | then.keys())
        if Decimal(str(then.get(c, {}).get("balance", 0))) != Decimal(str(now.get(c, {}).get("balance", 0)))
    ]
    later = Accrual.objects.filter(org=ctx.org, date__lte=end, status="consumed").select_related("bill")
    return {
        "number": snap.number,
        "at": snap.at.isoformat(),
        "digest": snap.digest,
        "data": snap.data,
        "differences": diffs,
        "later_invoices": [
            {
                "accrual": str(a),
                "estimated": a.amount,
                "invoice": str(a.bill),
                "date": a.bill.date,
                "actual": a.bill.subtotal,
                "difference": a.bill.subtotal - a.amount,
                "note": "El costo se reconoció en el mes del servicio. La diferencia queda en el mes de la factura.",
            }
            for a in later
            if getattr(a, "bill", None) and a.bill.date > end
        ],
    }


class CloseIn(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=1000)


@command("periods/<uuid:pk>/close", cap="period.close", body=CloseIn, on="periods", summary="Aprobar el cierre")
def close(ctx, period, data):
    return services.close(period, data.get("reason", ""))


@command(
    "periods/<uuid:pk>/reopen", risky=True, cap="period.reopen", body=Reason, on="periods", summary="Reabrir con motivo"
)
def reopen(ctx, period, data):
    return services.reopen(period, data["reason"])


class StepIn(serializers.Serializer):
    step = serializers.ChoiceField([k for k, _, _ in services.STEPS])


@command(
    "periods/<uuid:pk>/step",
    cap="report.read",
    body=StepIn,
    on="periods",
    summary="Marcar una etapa como revisada",
    financial=False,
)
def step(ctx, period, data):
    if period.status == "closed":
        raise Conflict("already_closed", "Este mes ya está cerrado.")
    period.steps = {**period.steps, data["step"]: {"by": str(current().user), "at": date.today().isoformat()}}
    period.save()
    return period
