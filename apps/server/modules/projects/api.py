from datetime import date

from core.api import RESOURCES, ExactDecimal, Money, Resource, command, find, query, ref, register
from core.context import current
from core.errors import Conflict, DomainError
from core.money import ZERO
from rest_framework import serializers

from . import services
from .models import (
    ContractDocument,
    ContractItem,
    ContractVersion,
    JointVenture,
    Milestone,
    OfferLine,
    OfferVersion,
    Opportunity,
    Policy,
    ProgressClaim,
    Project,
    RevenueRecognition,
    StaffAssignment,
    TimeEntry,
    VentureMember,
    VentureReport,
)


def is_draft(o):
    return o.status == "draft"


def numbered(parent, field="number"):
    """Next consecutive inside the parent for a new version or claim."""

    def assign(obj):
        if obj._state.adding:
            last = type(obj).objects.filter(**{parent: getattr(obj, parent)}).order_by(f"-{field}").first()
            setattr(obj, field, getattr(last, field) + 1 if last else 1)

    return assign


register(
    Resource(
        "opportunities",
        Opportunity,
        "Ofertas y licitaciones",
        "oportunidad",
        read="project.read",
        write="opportunity.write",
        section="work",
        fields="name party responsible modality payment_form deadline probability status requirements financials",
        order="deadline",
        list_fields="name party deadline status",
        filters="status party",
        extra={
            "indexes": lambda o: [
                {**x, "value": None if x["value"] is None else str(x["value"])}
                for x in services.liquidity_indexes(o.financials)
            ]
        },
    )
)


def _totals(offer):
    from core.api import plain

    return plain(services.offer_totals(offer))


register(
    Resource(
        "offers",
        OfferVersion,
        "Versiones de oferta",
        "versión de oferta",
        read="project.read",
        write="opportunity.write",
        section="work",
        fields="opportunity number factor factor_covers margin vat status notes",
        editable_fields="opportunity factor factor_covers margin vat notes",
        filters="opportunity status",
        can_edit=is_draft,
        before_save=numbered("opportunity"),
        extra={"totals": _totals},
    )
)


def _offer_open(line):
    if line.offer.status != "draft":
        raise Conflict("offer_locked", "Esta versión ya se aprobó. Crea una copia para ajustarla.")


register(
    Resource(
        "offer-lines",
        OfferLine,
        "Componentes de la oferta",
        "componente",
        read="project.read",
        write="opportunity.write",
        section="work",
        fields="offer kind description quantity rate dedication periods unit source",
        filters="offer kind",
        order="created_at",
        can_edit=lambda x: x.offer.status == "draft",
        before_save=_offer_open,
    )
)


def _project_money(p):
    return {
        "value": f"{p.contract_value:.2f}",
        "claimed": f"{p.claimed:.2f}",
        "remaining": f"{p.contract_value - p.claimed:.2f}",
    }


register(
    Resource(
        "projects",
        Project,
        "Proyectos",
        "proyecto",
        read="project.read",
        write="project.write",
        section="work",
        project_path="self",
        order="code",
        fields="code name party municipality cost_center director team status contract_number billing start end supervisor guarantee_rate "
        "guarantee_terms advance_rate payment_days estimate_to_complete estimate_note",
        list_fields="code name party status end",
        editable_fields="code name party municipality cost_center director team contract_number billing start end supervisor guarantee_rate "
        "guarantee_terms advance_rate payment_days estimate_to_complete estimate_note",
        filters="status party",
        extra={"contract": _project_money},
    )
)
register(
    Resource(
        "contract-changes",
        ContractVersion,
        "Contrato y otrosíes",
        "cambio del contrato",
        read="project.read",
        write="project.write",
        section="work",
        project_path="project",
        fields="project kind value new_end effective description status approved_by",
        editable_fields="project kind value new_end effective description",
        filters="project status kind",
        can_edit=is_draft,
    )
)
register(
    Resource(
        "contract-items",
        ContractItem,
        "Conceptos contratados",
        "concepto contratado",
        read="project.read",
        write="project.write",
        section="work",
        project_path="project",
        fields="project description unit quantity rate",
        filters="project",
        order="created_at",
        can_edit=lambda i: not i.claimline_set.exists(),
    )
)
register(
    Resource(
        "milestones",
        Milestone,
        "Entregables e hitos",
        "hito",
        read="project.read",
        write="project.write",
        section="work",
        project_path="project",
        fields="project name due_date billing_percent requirements done_at accepted_at observations",
        filters="project",
        order="due_date",
    )
)


def _claim_extra(c):
    from core.api import plain

    inv = getattr(c, "invoice", None)
    return plain(
        {
            "check": services.claim_check(c),
            "expected_cash": c.expected_cash,
            "proposal": services.propose_deductions(c),
            "lines": [
                {
                    "item": x.item_id,
                    "description": x.description,
                    "previous": format(x.previous.normalize(), "f"),
                    "quantity": format(x.quantity.normalize(), "f"),
                    "rate": x.rate,
                    "amount": x.amount,
                }
                for x in c.lines.order_by("id")
            ],
            "invoice": {"id": inv.pk, "label": str(inv)} if inv else None,
        }
    )


register(
    Resource(
        "claims",
        ProgressClaim,
        "Actas de cobro",
        "acta",
        read="project.read",
        write="project.write",
        section="work",
        project_path="project",
        fields="project number start end subtotal vat vat_basis advance advance_amount guarantee income_withholding municipal_withholding "
        "withholding_support status accepted_at acceptance_note",
        list_fields="project number end subtotal status",
        editable_fields="project start end subtotal vat vat_basis advance advance_amount guarantee income_withholding municipal_withholding withholding_support",
        filters="project status",
        can_edit=lambda c: c.status in ("draft", "rejected"),
        before_save=numbered("project"),
        extra={"detail": _claim_extra},
    )
)


def _time_guard(t):
    if t.hours <= 0 or t.hours > 100:
        raise DomainError(
            "bad_hours", "Revisa las horas de la semana.", fields={"hours": "Escribe entre 1 y 100 horas."}
        )


register(
    Resource(
        "time-entries",
        TimeEntry,
        "Horas de trabajo",
        "registro de horas",
        read="project.read",
        write="project.write",
        section="work",
        project_path="project",
        fields="person project week phase hours kind note approved",
        editable_fields="person project week phase hours kind note",
        filters="person project approved kind",
        can_edit=lambda t: not t.approved,
        before_save=_time_guard,
        order="-week",
    )
)
register(
    Resource(
        "staff",
        StaffAssignment,
        "Personal del contrato",
        "persona asignada",
        read="project.read",
        write="project.write",
        section="work",
        project_path="project",
        fields="project person profile dedication start end authorized replaces",
        filters="project person",
    )
)
register(
    Resource(
        "policies",
        Policy,
        "Pólizas",
        "póliza",
        read="project.read",
        write="project.write",
        section="work",
        order="end",
        fields="project insurer number coverage insured_value premium start end",
        filters="project",
    )
)
register(
    Resource(
        "contract-documents",
        ContractDocument,
        "Expediente del cliente",
        "documento del expediente",
        read="project.read",
        write="project.write",
        section="work",
        project_path="project",
        order="position",
        filters="project claim channel status",
        fields="project claim name position channel responsible status filing_number filed_at rejection",
        help="Documentos que pide el cliente, en orden, con su radicado. Cauce no los envía.",
    )
)
register(
    Resource(
        "recognitions",
        RevenueRecognition,
        "Ingresos reconocidos por avance",
        "ingreso reconocido",
        read="project.read",
        write="ledger.write",
        section="books",
        project_path="project",
        fields="project claim date amount basis reliable billed posted",
        editable_fields="project claim date amount basis reliable",
        filters="project posted",
        can_edit=lambda r: not r.posted,
    )
)


def _members(v):
    total = sum((m.percent for m in v.members.all()), ZERO)
    return {"total_percent": format(total.normalize(), "f"), "complete": total == 100}


register(
    Resource(
        "ventures",
        JointVenture,
        "Consorcios y uniones temporales",
        "acuerdo",
        read="project.read",
        write="project.write",
        section="work",
        fields="name kind nit project representative invoicing_mode bank_account status",
        filters="status project",
        extra={"members": _members},
    )
)


def _member_guard(m):
    others = sum((x.percent for x in m.venture.members.exclude(pk=m.pk)), ZERO)
    if m.percent <= 0 or others + m.percent > 100:
        raise DomainError(
            "percent",
            "Las participaciones no pueden sumar más de 100 %.",
            fields={"percent": f"Queda disponible {100 - others} %."},
        )


register(
    Resource(
        "venture-members",
        VentureMember,
        "Integrantes del acuerdo",
        "integrante",
        read="project.read",
        write="project.write",
        section="work",
        fields="venture party is_us percent",
        filters="venture",
        before_save=_member_guard,
    )
)


def _share(r):
    return {k: f"{r.share(getattr(r, k)):.2f}" for k in ("income", "costs", "withholdings")} | {
        "contributions_difference": f"{r.contributions - r.contributions_books:.2f}"
    }


register(
    Resource(
        "venture-reports",
        VentureReport,
        "Cortes de los acuerdos",
        "corte del acuerdo",
        read="project.read",
        write="ledger.write",
        section="work",
        fields="venture date income costs withholdings contributions contributions_books certified posted",
        editable_fields="venture date income costs withholdings contributions contributions_books certified",
        filters="venture posted",
        can_edit=lambda r: not r.posted,
        extra={"our_share": _share},
    )
)


@command(
    "offers/<uuid:pk>/copy",
    cap="opportunity.write",
    on="offers",
    summary="Copiar para ajustar sin tocar la versión anterior",
)
def offer_copy(ctx, offer, data):
    return services.copy_offer(offer)


@command("offers/<uuid:pk>/approve", cap="contract.approve", on="offers", summary="Aprobar la versión")
def offer_approve(ctx, offer, data):
    return services.approve_offer(offer)


class ConvertIn(serializers.Serializer):
    code = serializers.CharField(max_length=30)
    name = serializers.CharField(max_length=200, required=False)
    municipality = serializers.CharField(max_length=80, required=False, allow_blank=True)
    contract_number = serializers.CharField(max_length=80, required=False, allow_blank=True)
    start = serializers.DateField(required=False, allow_null=True)
    end = serializers.DateField(required=False, allow_null=True)


@command(
    "offers/<uuid:pk>/convert",
    cap="project.write",
    body=ConvertIn,
    on="offers",
    summary="Convertir la versión aprobada en proyecto",
)
def offer_convert(ctx, offer, data):
    if RESOURCES["projects"].model.objects.filter(org=ctx.org, code=data["code"]).exists():
        raise Conflict("duplicate_code", "Ya existe un proyecto con ese código.", fields={"code": "Usa otro código."})
    return services.convert_offer(offer, data)


@command(
    "contract-changes/<uuid:pk>/approve",
    cap="contract.approve",
    on="contract-changes",
    summary="Registrar la firma del cambio",
)
def change_approve(ctx, change, data):
    return services.approve_change(change)


@query(
    "projects/<uuid:pk>/financials",
    cap="project.read",
    summary="Seis medidas del proyecto a una fecha",
    params=("until",),
)
def project_financials(ctx, request, pk):
    until = request.query_params.get("until")
    return services.financials(find("projects", ctx, pk), date.fromisoformat(until) if until else None)


class ProjectStatusIn(serializers.Serializer):
    status = serializers.ChoiceField(["active", "finished", "settled"])
    reason = serializers.CharField(min_length=5)


@command(
    "projects/<uuid:pk>/status",
    cap="project.write",
    body=ProjectStatusIn,
    on="projects",
    summary="Terminar o liquidar el proyecto",
)
def project_status(ctx, project, data):
    if data["status"] == "settled":
        if project.claims.exclude(status__in=["accepted", "approved"]).exists():
            raise Conflict("open_claims", "Hay actas sin aprobar. Resuélvelas antes de liquidar.")
        if project.accrual_set.filter(status="open").exists():
            raise Conflict("open_accruals", "Hay costos esperando factura. Confírmalos antes de liquidar.")
    project.status = data["status"]
    project.save()
    return project


class ClaimLineIn(serializers.Serializer):
    item = ref(ContractItem, False)
    description = serializers.CharField(max_length=200, required=False)
    quantity = ExactDecimal(max_digits=18, decimal_places=6)
    rate = Money(required=False)

    def validate(self, data):
        if not data.get("item") and not (data.get("description") and data.get("rate") is not None):
            raise serializers.ValidationError("Elige un concepto contratado o escribe la descripción y la tarifa.")
        return data


class ClaimLinesIn(serializers.Serializer):
    lines = ClaimLineIn(many=True)


@command(
    "claims/<uuid:pk>/lines",
    cap="project.write",
    body=ClaimLinesIn,
    on="claims",
    summary="Registrar cantidades del acta",
)
def claim_lines(ctx, claim, data):
    return services.set_claim_lines(claim, data["lines"])


@command("claims/<uuid:pk>/submit", cap="project.write", on="claims", summary="Enviar el acta a validación")
def claim_submit(ctx, claim, data):
    return services.submit_claim(claim)


@command("claims/<uuid:pk>/approve", cap="claim.approve", on="claims", summary="Validar el avance técnico")
def claim_approve(ctx, claim, data):
    from modules.finance.services import independent

    independent(ctx.org, "claim.approve", current().user, claim.submitted_by)
    return services.approve_claim(claim)


class RejectIn(serializers.Serializer):
    reason = serializers.CharField(min_length=5)


@command("claims/<uuid:pk>/reject", cap="claim.approve", body=RejectIn, on="claims", summary="Devolver el acta")
def claim_reject(ctx, claim, data):
    if claim.status not in ("review", "approved") or getattr(claim, "invoice", None):
        raise Conflict("claim_locked", "Esta acta ya no se puede devolver.")
    claim.status, claim.acceptance_note = "rejected", data["reason"]
    claim.save()
    return claim


class AcceptIn(serializers.Serializer):
    date = serializers.DateField()
    note = serializers.CharField(max_length=300)


@command(
    "claims/<uuid:pk>/accept",
    cap="project.write",
    body=AcceptIn,
    on="claims",
    summary="Registrar la aceptación del cliente",
)
def claim_accept(ctx, claim, data):
    return services.accept_claim(claim, data["date"], data["note"])


@command("claims/<uuid:pk>/invoice", cap="invoice.write", on="claims", summary="Crear el borrador de factura del acta")
def claim_invoice(ctx, claim, data):
    return services.invoice_claim(claim)


@query("claims/<uuid:pk>/billing-preview", cap="project.read", summary="Qué se cobra y qué llega al banco")
def billing_preview(ctx, request, pk):
    c = find("claims", ctx, pk)
    return {
        "rows": [
            {"label": "Valor del acta antes de IVA", "amount": c.subtotal, "sign": 1},
            {"label": "IVA informado", "amount": c.vat, "sign": 1},
            {"label": "Anticipo que se descuenta", "amount": c.advance_amount, "sign": -1},
            {"label": "Retención de renta", "amount": c.income_withholding, "sign": -1},
            {"label": "Retención de ICA", "amount": c.municipal_withholding, "sign": -1},
            {"label": "Garantía que retiene el cliente", "amount": c.guarantee, "sign": -1},
        ],
        "expected_cash": c.expected_cash,
        "check": services.claim_check(c),
        "fiscal_note": "La fecha de la factura y la causación del IVA se revisan aparte. Aceptar el acta no las decide.",
    }


@command("time-entries/<uuid:pk>/approve", cap="claim.approve", on="time-entries", summary="Aprobar las horas")
def time_approve(ctx, entry, data):
    if entry.approved:
        raise Conflict("already_approved", "Estas horas ya se aprobaron.")
    entry.approved = True
    entry.save()
    return entry


@command(
    "recognitions/<uuid:pk>/post", cap="ledger.write", on="recognitions", summary="Reconocer el ingreso con su memoria"
)
def recognition_post(ctx, rec, data):
    return services.recognize(rec)


@command(
    "venture-reports/<uuid:pk>/post",
    cap="ledger.write",
    on="venture-reports",
    summary="Registrar solo nuestra participación",
)
def venture_post(ctx, report, data):
    from modules.ledger.services import Cr, Dr, post

    if report.posted:
        raise Conflict("already_posted", "Este corte ya se registró.")
    if not report.certified:
        raise DomainError("certificate_missing", "Falta la certificación del administrador del acuerdo.")
    if not _members(report.venture)["complete"]:
        raise DomainError("percent", "Las participaciones del acuerdo no suman 100 %.")
    income, costs, held = (report.share(getattr(report, k)) for k in ("income", "costs", "withholdings"))
    dims = {"project": report.venture.project}
    net = income - costs - held
    lines = [Dr("subcontract", costs, **dims), Dr("withholdings_receivable", held), Cr("revenue", income, **dims)]
    lines.append(Dr("customers", net, **dims) if net > 0 else Cr("suppliers", -net))
    post(ctx.org, report.date, f"Participación en {report.venture}", lines, source=report)
    report.posted = True
    report.save()
    return report
