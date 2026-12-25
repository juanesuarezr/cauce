from datetime import date

from core.api import ActionNote, ExactDecimal, Money, Resource, command, find, plain, query, ref, register
from core.errors import Conflict, DomainError
from core.models import CostCenter, next_number
from django.utils import timezone
from rest_framework import serializers

from modules.ledger.models import Account
from modules.projects.models import Project

from . import services
from .models import (
    CATEGORIES,
    AllocationBatch,
    Campaign,
    LabQuote,
    LabQuoteLine,
    Occurrence,
    OrderCost,
    ReportVersion,
    Sample,
    ServiceItem,
    ServiceOrder,
)


def _quote_number(quote):
    if not quote.number:
        quote.number = next_number(quote.org, "lab-quote", "COT-")


register(
    Resource(
        "lab-quotes",
        LabQuote,
        "Cotizaciones de laboratorio",
        "cotización",
        read="lab.read",
        write="lab.commercial",
        section="work",
        fields="number revision party water_type points days valid_until conditions status approval_evidence",
        editable_fields="party water_type points days valid_until conditions",
        before_save=_quote_number,
        filters="status party",
        can_edit=lambda q: q.status == "draft",
        extra={"totals": lambda q: plain(services.quote_total(q))},
    )
)


def _quote_open(line):
    if line.quote.status != "draft":
        raise Conflict("quote_locked", "Esta cotización ya se aprobó. Crea una versión nueva.")
    if line.package and line.package.quote_id != line.quote_id:
        raise DomainError("package", "El paquete es de otra cotización.")
    if line._state.adding:
        line.capability = "unknown"


register(
    Resource(
        "lab-quote-lines",
        LabQuoteLine,
        "Conceptos cotizados",
        "concepto",
        read="lab.read",
        write="lab.commercial",
        section="work",
        fields="quote concept unit quantity price package capability capability_evidence",
        order="created_at",
        editable_fields="quote concept unit quantity price package",
        filters="quote",
        before_save=_quote_open,
        can_edit=lambda x: x.quote.status == "draft",
    )
)


def _order_guard(order):
    if order.kind == "internal":
        if not order.project:
            raise DomainError(
                "project_required", "Elige el proyecto que asume el costo.", fields={"project": "Elige el proyecto."}
            )
        order.party = None
    elif not order.party:
        raise DomainError("payer_required", "Elige quién paga este trabajo.", fields={"party": "Elige el cliente."})
    if order._state.adding and not order.number:
        order.number = services.new_order_number(order.org)


def _order_summary(o):
    states = dict.fromkeys(("pending", "accepted", "rejected", "missing"), 0)
    for s in o.samples.values_list("status", flat=True):
        states[s] += 1
    return {"samples": states, "campaigns": [str(c) for c in o.campaigns.all()]}


register(
    Resource(
        "lab-orders",
        ServiceOrder,
        "Órdenes de laboratorio",
        "orden",
        read="lab.read",
        write="lab.write",
        section="work",
        order="-date",
        fields="number kind party final_customer project quote cost_center contract_ref municipality water_type date due_date budget credit_days "
        "approval_evidence acceptance_required accepted_at status transferred external_id",
        list_fields="number kind party project date status",
        editable_fields="kind party final_customer project quote cost_center contract_ref municipality water_type date due_date budget credit_days "
        "approval_evidence acceptance_required accepted_at status external_id",
        filters="kind party project status",
        before_save=_order_guard,
        can_edit=lambda o: o.status not in ("settled", "cancelled"),
        extra={"summary": _order_summary},
    )
)
register(
    Resource(
        "campaigns",
        Campaign,
        "Salidas de campo",
        "salida de campo",
        read="lab.read",
        write="lab.write",
        section="work",
        order="-date",
        fields="name date route responsible vehicle custody orders budget done",
        filters="done orders",
    )
)
register(
    Resource(
        "samples",
        Sample,
        "Muestras",
        "muestra",
        read="lab.read",
        write="lab.write",
        section="work",
        order="code",
        fields="code order campaign point status received_at received_by exception decision decision_note",
        filters="order campaign status decision",
        editable_fields="order campaign code point",
        can_edit=lambda s: s.status == "pending",
    )
)
register(
    Resource(
        "service-items",
        ServiceItem,
        "Conceptos de la orden",
        "concepto de la orden",
        read="lab.read",
        write="lab.write",
        section="work",
        fields="order concept unit package price quoted authorized received processed outsourced reported",
        filters="order package",
        order="created_at",
        before_save=lambda i: _item_guard(i),
    )
)


def _item_guard(item):
    if not item._state.adding:
        old = ServiceItem.objects.get(pk=item.pk)
        unit = getattr(item, "billableunit", None)
        if unit and unit.billed and (old.price != item.price or old.unit != item.unit or item.authorized < unit.billed):
            raise Conflict(
                "already_billed", "Este concepto ya se cobró. No se puede cambiar su precio ni reducir lo autorizado."
            )
    if item.package and item.package.order_id != item.order_id:
        raise DomainError("package", "El paquete es de otra orden.")


register(
    Resource(
        "occurrences",
        Occurrence,
        "Novedades del trabajo",
        "novedad",
        read="lab.read",
        write="lab.write",
        section="work",
        fields="order kind description quantity cost price decision evidence decided_by",
        editable_fields="order kind description quantity cost price",
        filters="order kind decision",
        can_edit=lambda o: o.decision == "pending",
        after_save=lambda o, created: services.occurrence_cost(o),
    )
)


def _report_number(r):
    if r._state.adding:
        last = ReportVersion.objects.filter(order=r.order).order_by("-number").first()
        r.number = last.number + 1 if last else 1


register(
    Resource(
        "reports-lab",
        ReportVersion,
        "Informes de laboratorio",
        "informe",
        read="lab.read",
        write="lab.write",
        section="work",
        fields="number order code samples authorized_by delivered_at delivery_proof change_reason status",
        editable_fields="order code samples change_reason",
        filters="order status",
        can_edit=lambda r: r.status == "draft",
        before_save=_report_number,
    )
)


def _cost_guard(c):
    if c.source_id:
        raise Conflict("has_source", "Este costo viene de otro registro. Corrígelo allá.")


register(
    Resource(
        "order-costs",
        OrderCost,
        "Costos de la orden",
        "costo",
        read="lab.read",
        write="lab.write",
        section="work",
        fields="order category description amount date",
        filters="order category",
        before_save=_cost_guard,
        can_edit=lambda c: not c.source_id,
    )
)


def _shares(b):
    return [
        {
            "target": str(x.order or x.project or x.cost_center),
            "weight": format(x.weight.normalize(), "f"),
            "amount": f"{x.amount:.2f}",
        }
        for x in b.lines.order_by("id")
    ]


register(
    Resource(
        "allocations",
        AllocationBatch,
        "Repartos de costos",
        "reparto",
        read="lab.read",
        section="work",
        filters="source_key",
        fields="name category amount basis basis_version date source_key account",
        extra={"lines": _shares},
    )
)


class EvidenceIn(serializers.Serializer):
    evidence = serializers.CharField(min_length=5, max_length=300)


@command(
    "lab-quotes/<uuid:pk>/approve",
    cap="lab.commercial",
    body=EvidenceIn,
    on="lab-quotes",
    summary="Registrar la aprobación del cliente",
)
def quote_approve(ctx, quote, data):
    return services.approve_quote(quote, data["evidence"])


@command("lab-quotes/<uuid:pk>/copy", cap="lab.commercial", on="lab-quotes", summary="Crear una versión nueva")
def quote_copy(ctx, quote, data):
    return services.copy_quote(quote)


class ScopeIn(serializers.Serializer):
    capability = serializers.ChoiceField(["own", "outsourced", "no"])
    evidence = serializers.CharField(min_length=5, max_length=300)


@command(
    "lab-quote-lines/<uuid:pk>/scope",
    cap="lab.release",
    body=ScopeIn,
    on="lab-quote-lines",
    summary="Calidad confirma el alcance de un concepto",
)
def quote_scope(ctx, line, data):
    line.capability, line.capability_evidence = data["capability"], data["evidence"]
    line.save()
    return line


@command("lab-orders/<uuid:pk>/load-quote", cap="lab.write", on="lab-orders", summary="Traer los conceptos aprobados")
def load_quote(ctx, order, data):
    return services.open_from_quote(order)


class SamplesIn(serializers.Serializer):
    codes = serializers.ListField(child=serializers.CharField(max_length=60), min_length=1, max_length=500)
    point = serializers.CharField(max_length=160, required=False, allow_blank=True)
    campaign = ref(Campaign, False)


@command(
    "lab-orders/<uuid:pk>/samples",
    cap="lab.write",
    body=SamplesIn,
    on="lab-orders",
    summary="Registrar códigos escritos o leídos con escáner",
)
def add_samples(ctx, order, data):
    rows = services.add_samples(order, data["codes"], data.get("point", ""), data.get("campaign"))
    return {"created": len(rows)}


class ReceiveIn(serializers.Serializer):
    status = serializers.ChoiceField(["accepted", "rejected", "missing"])
    received_by = serializers.CharField(max_length=120)
    exception = serializers.CharField(max_length=300, required=False, allow_blank=True)


@command(
    "samples/<uuid:pk>/receive",
    cap="lab.write",
    body=ReceiveIn,
    on="samples",
    summary="Registrar el estado informado por el técnico",
)
def sample_receive(ctx, sample, data):
    return services.receive_sample(
        sample, data["status"], data["received_by"], data.get("exception", ""), timezone.now()
    )


class ReceiveAllIn(serializers.Serializer):
    received_by = serializers.CharField(max_length=120)


@command(
    "lab-orders/<uuid:pk>/receive-all",
    cap="lab.write",
    body=ReceiveAllIn,
    on="lab-orders",
    summary="Aceptar todas las muestras pendientes",
)
def receive_all(ctx, order, data):
    pending = order.samples.filter(status="pending")
    n = 0
    for s in pending:
        services.receive_sample(s, "accepted", data["received_by"], "", timezone.now())
        n += 1
    return {"received": n}


class DecideSampleIn(serializers.Serializer):
    decision = serializers.ChoiceField(["repeat_us", "repeat_client", "cancel"])
    note = serializers.CharField(min_length=5, max_length=300)


@command(
    "samples/<uuid:pk>/decide",
    cap="lab.commercial",
    body=DecideSampleIn,
    on="samples",
    summary="Decidir qué hacer con una muestra rechazada",
)
def sample_decide(ctx, sample, data):
    return services.decide_sample(sample, data["decision"], data["note"])


class DecideIn(serializers.Serializer):
    decision = serializers.ChoiceField(["absorb", "charge"])
    evidence = serializers.CharField(max_length=300, required=False, allow_blank=True)


@command(
    "occurrences/<uuid:pk>/decide",
    cap="lab.commercial",
    body=DecideIn,
    on="occurrences",
    summary="Decidir quién asume el costo",
)
def occurrence_decide(ctx, occ, data):
    return services.decide_occurrence(occ, data["decision"], data.get("evidence", ""))


class ReleaseIn(serializers.Serializer):
    authorized_by = serializers.CharField(max_length=120)
    date = serializers.DateField()
    proof = serializers.CharField(max_length=300)


@command(
    "reports-lab/<uuid:pk>/release",
    cap="lab.release",
    body=ReleaseIn,
    on="reports-lab",
    summary="Autorizar y registrar la entrega",
)
def report_release(ctx, report, data):
    return services.release_report(report, data["authorized_by"], data["date"], data["proof"])


@query("lab/orders/<uuid:pk>/costs", cap="lab.read", summary="Costo de la orden con cada sumando")
def costs(ctx, request, pk):
    return services.order_costs(find("lab-orders", ctx, pk))


@query("lab/orders/<uuid:pk>/billable-units", cap="lab.read", summary="Qué se puede cobrar y por qué no lo demás")
def units(ctx, request, pk):
    rows = services.billing_rows(find("lab-orders", ctx, pk))
    return {"rows": rows, "total": sum((r["amount"] for r in rows), services.ZERO)}


@query("lab/orders/<uuid:pk>/reconcile", cap="lab.read", summary="Cotizado, autorizado, procesado, reportado y cobrado")
def reconcile(ctx, request, pk):
    order = find("lab-orders", ctx, pk)
    billed = {r["id"]: r["billed"] for r in services.billing_rows(order) if r["kind"] == "item"}
    out = []
    for i in order.items.order_by("created_at"):
        gaps = []
        if i.authorized != i.quoted:
            gaps.append("Lo autorizado cambió frente a la cotización")
        if i.processed + i.outsourced > i.authorized:
            gaps.append("Se procesó más de lo autorizado")
        if i.reported != i.authorized:
            gaps.append("Lo reportado no coincide con lo autorizado")
        if i.reported > i.processed + i.outsourced:
            gaps.append("Se reportó algo que no figura como procesado")
        out.append(
            {
                "id": i.pk,
                "concept": i.concept,
                "quoted": i.quoted,
                "authorized": i.authorized,
                "received": i.received,
                "processed": i.processed,
                "outsourced": i.outsourced,
                "reported": i.reported,
                "billed": billed.get(i.pk, 0),
                "gaps": gaps,
            }
        )
    return {"rows": out}


class WantIn(serializers.Serializer):
    id = serializers.UUIDField()
    quantity = ExactDecimal(max_digits=18, decimal_places=6)


class BillOrderIn(serializers.Serializer):
    units = WantIn(many=True, required=False)


@command(
    "lab/orders/<uuid:pk>/invoice",
    cap="invoice.write",
    body=BillOrderIn,
    on="lab-orders",
    summary="Liquidar lo autorizado en un borrador de factura",
)
def order_invoice(ctx, order, data):
    return services.bill_order(order, data.get("units"))


class DayIn(ActionNote):
    date = serializers.DateField(required=False)


@command(
    "lab/orders/<uuid:pk>/allocate",
    cap="lab.allocate",
    body=DayIn,
    on="lab-orders",
    summary="Llevar el costo al proyecto, una sola vez",
)
def order_transfer(ctx, order, data):
    return services.transfer_internal(order, data.get("date") or date.today())


class TargetIn(serializers.Serializer):
    order = ref(ServiceOrder, False)
    project = ref(Project, False)
    cost_center = ref(CostCenter, False)
    weight = ExactDecimal(max_digits=18, decimal_places=6, min_value=0)

    def validate(self, data):
        if sum(bool(data.get(k)) for k in ("order", "project", "cost_center")) != 1:
            raise serializers.ValidationError("Cada fila reparte a una sola orden, proyecto o centro de costo.")
        return data


class AllocateIn(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    category = serializers.ChoiceField([k for k, _ in CATEGORIES])
    amount = Money()
    basis = serializers.CharField(max_length=200)
    basis_version = serializers.CharField(max_length=40, default="1")
    source_key = serializers.CharField(max_length=160)
    date = serializers.DateField()
    account = ref(Account, False)
    targets = TargetIn(many=True)


@command("lab/allocations", cap="lab.allocate", body=AllocateIn, summary="Repartir un costo compartido")
def allocate(ctx, _, data):
    return services.allocate(ctx.org, day=data.pop("date"), **data)
