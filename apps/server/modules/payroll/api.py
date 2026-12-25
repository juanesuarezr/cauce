from datetime import date

from core.api import Money, Resource, command, find, query, ref, register
from core.errors import Conflict, DomainError
from rest_framework import serializers

from modules.files.services import has_support
from modules.finance.models import BankAccount

from . import services
from .models import Employee, PayrollEvent, PayrollRun, Payslip

register(
    Resource(
        "employees",
        Employee,
        "Personas en nómina",
        "empleado",
        read="payroll.read",
        write="payroll.write",
        section="people",
        order="start",
        fields="party contract position start end end_reason salary cost_center risk_class health_provider pension_fund severance_fund vacation_taken",
        list_fields="party position start contract",
        filters="contract cost_center",
    )
)


def _reset_event(e):
    e.approved = False


register(
    Resource(
        "payroll-events",
        PayrollEvent,
        "Novedades de nómina",
        "novedad",
        read="payroll.read",
        write="payroll.write",
        section="people",
        fields="employee kind date days amount support recovered approved",
        editable_fields="employee kind date days amount support health_note recovered",
        filters="employee kind approved",
        can_edit=lambda e: not e.approved,
        before_save=_reset_event,
    )
)


def _run_totals(r):
    from core.api import plain

    slips = list(r.slips.all())
    total = lambda f: sum((getattr(s, f) for s in slips), services.ZERO)  # noqa: E731
    return plain(
        {
            "people": len(slips),
            **{f: total(f) for f in ("earnings", "deductions", "net", "employer", "provisions", "cost")},
        }
    )


register(
    Resource(
        "payroll-runs",
        PayrollRun,
        "Nóminas",
        "nómina",
        read="payroll.read",
        write="payroll.write",
        section="people",
        order="-year",
        fields="year month kind adjusts status approved_by pila_receipt electronic_receipt",
        editable_fields="year month",
        can_edit=lambda r: r.status == "draft",
        filters="status kind year",
        extra={"totals": _run_totals},
    )
)
register(
    Resource(
        "payslips",
        Payslip,
        "Desprendibles",
        "desprendible",
        read="payroll.read",
        section="people",
        filters="run employee",
        fields="run employee lines earnings deductions net employer provisions delivered",
    )
)


@command("payroll-events/<uuid:pk>/approve", cap="payroll.write", on="payroll-events", summary="Aprobar la novedad")
def event_approve(ctx, event, data):
    if event.approved:
        raise Conflict("already_approved", "Esta novedad ya se aprobó.")
    event.approved = True
    event.save()
    if event.kind == "vacation":
        e = Employee.objects.get(pk=event.employee_id)
        e.vacation_taken += event.days
        e.save()
    return event


@command(
    "payroll-runs/<uuid:pk>/simulate", cap="payroll.write", on="payroll-runs", summary="Calcular sin comprometer nada"
)
def simulate(ctx, run, data):
    return services.simulate(run)


@query("payroll-runs/<uuid:pk>/variations", cap="payroll.read", summary="Cambios frente a la nómina anterior")
def variations(ctx, request, pk):
    return {"results": services.variations(find("payroll-runs", ctx, pk))}


@command("payroll-runs/<uuid:pk>/approve", cap="payroll.approve", on="payroll-runs", summary="Aprobar la nómina")
def approve(ctx, run, data):
    return services.approve(run)


@command("payroll-runs/<uuid:pk>/post", cap="payroll.post", on="payroll-runs", summary="Contabilizar la nómina")
def post(ctx, run, data):
    return services.post_run(run)


class PayIn(serializers.Serializer):
    bank_account = ref(BankAccount)


@command(
    "payslips/<uuid:pk>/pay", cap="payroll.post", body=PayIn, on="payslips", summary="Preparar el pago de una persona"
)
def pay(ctx, slip, data):
    return services.pay_slip(slip, data["bank_account"])


@command(
    "payslips/<uuid:pk>/delivered", cap="payroll.write", on="payslips", summary="Registrar la entrega del desprendible"
)
def delivered(ctx, slip, data):
    slip.delivered = True
    slip.save()
    return slip


class ReceiptIn(serializers.Serializer):
    kind = serializers.ChoiceField(["pila", "electronic"])
    reference = serializers.CharField(max_length=120)


@command(
    "payroll-runs/<uuid:pk>/receipt",
    cap="payroll.write",
    body=ReceiptIn,
    on="payroll-runs",
    summary="Registrar planilla o soporte electrónico",
)
def receipt(ctx, run, data):
    if not has_support(run):
        raise DomainError("support_missing", "Adjunta el comprobante.", fields={"support": "Sube el comprobante."})
    field = "pila_receipt" if data["kind"] == "pila" else "electronic_receipt"
    setattr(run, field, data["reference"])
    run.save()
    return run


class AdjustIn(serializers.Serializer):
    employee = ref(Employee)
    amount = Money()
    date = serializers.DateField()
    reason = serializers.CharField(min_length=5, max_length=200)


@command(
    "payroll-runs/<uuid:pk>/adjust",
    cap="payroll.post",
    body=AdjustIn,
    on="payroll-runs",
    summary="Ajustar conservando la original",
)
def adjust(ctx, run, data):
    return services.adjust(run, data["employee"], data["amount"], data["reason"], data["date"])


@query("employees/<uuid:pk>/benefits", cap="payroll.read", summary="Vacaciones y prestaciones acumuladas")
def benefits(ctx, request, pk):
    return services.benefits(find("employees", ctx, pk), date.today())
