"""Payroll run: gather, simulate, review, approve, pay, post. Every rate comes from a versioned rule."""

from calendar import monthrange
from datetime import date
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import emit
from core.money import ZERO, cop, money, split_exact
from django.db.models import Q, Sum

from modules.compliance.engine import apply
from modules.finance.models import BankAccountVersion, PaymentIntent
from modules.finance.services import independent, prepare_payment
from modules.ledger.services import Cr, Dr, post
from modules.projects.models import TimeEntry

from .models import Employee, PayrollEvent, PayrollRun, Payslip

RULED = [
    ("transport", "Auxilio de transporte", "earning"),
    ("health_employee", "Salud, aporte de la persona", "deduction"),
    ("pension_employee", "Pensión, aporte de la persona", "deduction"),
    ("health_employer", "Salud, aporte de la empresa", "employer"),
    ("pension_employer", "Pensión, aporte de la empresa", "employer"),
    ("risk", "Riesgos laborales", "employer"),
    ("family_fund", "Caja de compensación", "employer"),
    ("severance", "Cesantías", "provision"),
    ("severance_interest", "Intereses a las cesantías", "provision"),
    ("service_bonus", "Prima de servicios", "provision"),
    ("vacation", "Vacaciones", "provision"),
]
SALARY_EVENTS = {"overtime", "commission"}
PAID_EVENTS = SALARY_EVENTS | {"bonus"}
DEDUCTIONS = {"loan", "garnishment", "other_deduction"}


def month_span(run):
    return date(run.year, run.month, 1), date(run.year, run.month, monthrange(run.year, run.month)[1])


def active_employees(org, start, end):
    return (
        Employee.objects.filter(org=org, start__lte=end)
        .filter(Q(end__isnull=True) | Q(end__gte=start))
        .select_related("party")
    )


def worked_days(employee, start, end) -> Decimal:
    """Commercial 30-day month, counted from entry or until exit."""
    first = max(employee.start, start).day if employee.start > start else 1
    last = 30 if not employee.end or employee.end >= end else min(employee.end.day, 30)
    return Decimal(max(min(last, 30) - min(first, 30) + 1, 0))


def simulate(run: PayrollRun) -> PayrollRun:
    if run.status not in ("draft", "simulated") or run.kind != "monthly":
        raise Conflict("run_locked", "Esta nómina ya se aprobó.")
    start, end = month_span(run)
    waiting = PayrollEvent.objects.filter(org=run.org, approved=False, date__range=(start, end))
    if waiting.exists():
        raise DomainError(
            "events_pending",
            f"Hay {waiting.count()} novedades sin aprobar.",
            next_action="Revisa las novedades del mes.",
        )
    people = list(active_employees(run.org, start, end))
    if not people:
        raise DomainError("no_employees", "No hay personas activas en este mes.")
    run.slips.all().delete()
    for e in people:
        events = list(e.events.filter(date__range=(start, end), approved=True))
        unpaid = sum((x.days for x in events if x.kind == "unpaid"), Decimal(0))
        days = worked_days(e, start, end) - unpaid
        if days < 0:
            raise DomainError("too_many_days", f"{e} tiene más días de licencia que días trabajados.")
        lines = [_line("salary", f"Salario ({days.normalize():f} días)", "earning", money(e.salary * days / 30))]
        for x in events:
            if x.kind in PAID_EVENTS and x.amount:
                lines.append(_line(x.kind, x.get_kind_display(), "earning", x.amount))
            elif x.kind in DEDUCTIONS and x.amount:
                lines.append(_line(x.kind, x.get_kind_display(), "deduction", x.amount))
        base = sum((Decimal(x["amount"]) for x in lines if x["kind"] == "earning" and x["concept"] != "bonus"), ZERO)
        facts = {"salary": e.salary, "base": base, "days": days, "risk_class": Decimal(e.risk_class)}
        for key, label, kind in RULED:
            value, rule = apply(run.org, f"payroll.{key}", end, facts, context=f"{run} · {e.pk}")
            if value:
                lines.append(_line(key, label, kind, value, f"{rule.key} {rule.number}"))
        totals = {
            k: sum((Decimal(x["amount"]) for x in lines if x["kind"] == k), ZERO)
            for k in ("earning", "deduction", "employer", "provision")
        }
        net = totals["earning"] - totals["deduction"]
        if net < 0:
            raise DomainError(
                "negative_net", f"Los descuentos de {e} superan lo devengado. Revisa los límites legales."
            )
        Payslip.objects.create(
            org=run.org,
            run=run,
            employee=e,
            lines=lines,
            earnings=totals["earning"],
            deductions=totals["deduction"],
            net=net,
            employer=totals["employer"],
            provisions=totals["provision"],
        )
    run.status, run.prepared_by = "simulated", current().user
    run.save()
    return run


def _line(concept, label, kind, amount, rule=""):
    return {"concept": concept, "label": label, "kind": kind, "amount": f"{amount:.2f}", "rule": rule}


def variations(run) -> list[dict]:
    before = PayrollRun.objects.filter(org=run.org, kind="monthly", status__in=["approved", "posted"]).filter(
        Q(year__lt=run.year) | Q(year=run.year, month__lt=run.month)
    )
    last = before.order_by("-year", "-month").first()
    old = {s.employee_id: s for s in last.slips.all()} if last else {}
    out = []
    for s in run.slips.select_related("employee__party"):
        prev = old.pop(s.employee_id, None)
        out.append(
            {
                "employee": str(s.employee),
                "net": s.net,
                "previous": prev.net if prev else None,
                "difference": s.net - prev.net if prev else None,
                "note": "" if prev else "No estaba en la nómina anterior",
            }
        )
    return out + [
        {
            "employee": str(s.employee),
            "net": ZERO,
            "previous": s.net,
            "difference": -s.net,
            "note": "Ya no está en la nómina",
        }
        for s in old.values()
    ]


def approve(run):
    if run.status != "simulated":
        raise Conflict("not_simulated", "Primero simula la nómina y revisa los cambios.")
    independent(run.org, "payroll.approve", current().user, run.prepared_by)
    run.status, run.approved_by = "approved", current().user
    run.save()
    emit("payroll.approved", run)
    return run


def distribution(slip: Payslip, start, end) -> list[tuple]:
    """Who bears the cost. Approved hours split it; they never add cost of their own."""
    rows = (
        TimeEntry.objects.filter(org=slip.org, person=slip.employee.party, approved=True, week__range=(start, end))
        .values("project")
        .annotate(h=Sum("hours"))
        .order_by("project")
    )
    if not rows:
        return [(None, slip.cost)]
    from modules.projects.models import Project

    projects = {p.pk: p for p in Project.objects.filter(pk__in=[r["project"] for r in rows])}
    shares = split_exact(slip.cost, [r["h"] for r in rows])
    return [(projects[r["project"]], s) for r, s in zip(rows, shares, strict=True)]


def post_run(run):
    if run.status != "approved":
        raise Conflict("not_approved", "La nómina debe estar aprobada para contabilizarla.")
    start, end = month_span(run)
    lines = []
    for s in run.slips.select_related("employee__party", "employee__cost_center"):
        party, center = s.employee.party, s.employee.cost_center
        for project, amount in distribution(s, start, end):
            lines.append(
                Dr(
                    "project_payroll" if project else "admin_payroll",
                    amount,
                    project=project,
                    cost_center=None if project else center,
                )
            )
        contributions = sum(
            (Decimal(x["amount"]) for x in s.lines if x["concept"] in ("health_employee", "pension_employee")), ZERO
        )
        recovered = sum((Decimal(x["amount"]) for x in s.lines if x["concept"] == "loan"), ZERO)
        others = s.deductions - contributions - recovered
        lines += [
            Cr("salaries_payable", s.net, party=party),
            Cr("payroll_contributions", contributions + s.employer, party=party),
            Cr("benefits_payable", s.provisions, party=party),
            Cr("employee_receivable", recovered, party=party),
            Cr("withholdings_payable", others, party=party),
        ]
    post(run.org, end, str(run), lines, source=run)
    run.status = "posted"
    run.save()
    emit("payroll.posted", run)
    return run


def pay_slip(slip: Payslip, bank_account):
    """One payment per person through the ordinary approval path."""
    if slip.run.status not in ("approved", "posted"):
        raise Conflict("not_approved", "La nómina debe estar aprobada antes de pagar.")
    live = PaymentIntent.objects.filter(
        source_model="payroll.payrollrun", source_id=slip.run_id, party=slip.employee.party
    )
    if found := live.exclude(status__in=["cancelled", "returned"]).first():
        raise Conflict(
            "payment_exists",
            f"Ya existe el pago {found.number} para esta persona.",
            existing={"resource": "payments", "id": str(found.pk)},
        )
    account = BankAccountVersion.objects.filter(party=slip.employee.party, status="verified").first()
    if account is None:
        raise DomainError(
            "account_missing",
            f"{slip.employee} no tiene una cuenta bancaria verificada.",
            next_action="Tesorería la registra en Dinero y gerencia la verifica.",
        )
    return prepare_payment(
        slip.org,
        bills=[],
        bank_account=bank_account,
        beneficiary=account,
        amount=slip.net,
        concept=f"Nómina {slip.run.month:02d}/{slip.run.year}",
        source=slip.run,
    )


def adjust(run: PayrollRun, employee: Employee, amount: Decimal, reason: str, day: date) -> PayrollRun:
    """A later correction is a new, explained run. The original stays as it was."""
    if run.status != "posted":
        raise Conflict("not_posted", "Solo se ajustan nóminas contabilizadas.")
    if not run.slips.filter(employee=employee).exists():
        raise DomainError("not_in_run", "Esa persona no estaba en la nómina original.")
    new = PayrollRun.objects.create(
        org=run.org,
        year=day.year,
        month=day.month,
        kind="adjustment",
        adjusts=run,
        status="posted",
        prepared_by=current().user,
    )
    kind = "earning" if amount > 0 else "deduction"
    Payslip.objects.create(
        org=run.org,
        run=new,
        employee=employee,
        lines=[_line("adjustment", reason, kind, abs(amount))],
        earnings=max(amount, ZERO),
        deductions=max(-amount, ZERO),
        net=amount,
    )
    value = abs(amount)
    pair = [
        Dr("admin_payroll", value, cost_center=employee.cost_center),
        Cr("salaries_payable", value, party=employee.party),
    ]
    if amount < 0:
        pair = [
            Dr("employee_receivable", value, party=employee.party),
            Cr("admin_payroll", value, cost_center=employee.cost_center),
        ]
    post(run.org, day, f"Ajuste de {run}: {reason} ({cop(amount)})", pair, source=new)
    return new


def benefits(employee: Employee, on: date) -> dict:
    """Accrued vacation days and booked benefits for one person."""
    from modules.ledger.models import JournalLine

    days = Decimal((min(employee.end or on, on) - employee.start).days + 1)
    earned = max(days, Decimal(0)) * 15 / 360
    t = JournalLine.objects.filter(
        org=employee.org, account__semantic="benefits_payable", party=employee.party, date__lte=on
    ).aggregate(c=Sum("credit"), d=Sum("debit"))
    return {
        "employee": str(employee),
        "days_worked": days,
        "vacation_taken": employee.vacation_taken,
        "vacation_earned_reference": earned.quantize(Decimal("0.01")),
        "vacation_note": "Referencia de 15 días por año. Confirma la regla vigente antes de liquidar.",
        "benefits_booked": (t["c"] or ZERO) - (t["d"] or ZERO),
    }
