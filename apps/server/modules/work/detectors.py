"""Checks over live data. Each returns how many records it examined and which ones need attention.

They never write. The same functions feed the task engine, the monthly close and the daily integrity review.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from core.models import CostCenter, Delegation, Job, Site
from core.money import ZERO, cop
from django.db.models import Count, F, Q, Sum

from modules.compliance.models import CorporateAct, Obligation, RuleVersion
from modules.files.models import AttachmentLink, Document
from modules.finance.models import (
    Advance,
    BankAccount,
    BankAccountVersion,
    BankLine,
    Bill,
    CashCount,
    Deduction,
    Expense,
    FiscalEvent,
    FxRate,
    Invoice,
    Loan,
    LoanInstallment,
    Party,
    PaymentIntent,
    PurchaseOrder,
    Settlement,
)
from modules.inventory.models import (
    DepreciationRun,
    Equipment,
    EquipmentUse,
    Item,
    Maintenance,
    StockCount,
    StockLot,
    StockMove,
    WasteRecord,
)
from modules.lab.models import (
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
from modules.lab.services import billing_rows, order_costs
from modules.ledger.models import Account, Accrual, JournalEntry, JournalLine, Period
from modules.ledger.services import balance, month_range
from modules.payroll.models import Employee, PayrollEvent, PayrollRun, Payslip
from modules.projects.models import (
    ContractDocument,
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
    VentureReport,
)
from modules.projects.services import claim_check, financials, liquidity_indexes, offer_totals

SOON = 30


@dataclass
class Scan:
    org: object
    start: date
    end: date

    def q(self, model, **kw):
        return model.objects.filter(org=self.org, **kw)

    @property
    def span(self):
        return (self.start, self.end)


DETECTORS: dict[str, Callable] = {}


def detector(name):
    def decorate(fn):
        DETECTORS[name] = fn
        return fn

    return decorate


RESOURCE = {
    Project: "projects",
    Invoice: "invoices",
    Bill: "bills",
    Party: "parties",
    BankAccountVersion: "party-accounts",
    Document: "documents",
    Opportunity: "opportunities",
    OfferVersion: "offers",
    ContractVersion: "contract-changes",
    Policy: "policies",
    ProgressClaim: "claims",
    Milestone: "milestones",
    Advance: "advances",
    TimeEntry: "time-entries",
    StaffAssignment: "staff",
    ContractDocument: "contract-documents",
    JointVenture: "ventures",
    VentureReport: "venture-reports",
    LabQuote: "lab-quotes",
    LabQuoteLine: "lab-quote-lines",
    ServiceOrder: "lab-orders",
    Campaign: "campaigns",
    Sample: "samples",
    ServiceItem: "service-items",
    Occurrence: "occurrences",
    ReportVersion: "reports-lab",
    OrderCost: "order-costs",
    StockLot: "lots",
    StockCount: "stock-counts",
    Item: "items",
    Equipment: "equipment",
    Maintenance: "maintenance",
    WasteRecord: "waste",
    Accrual: "accruals",
    Deduction: "deductions",
    BankLine: "bank-lines",
    BankAccount: "bank-accounts",
    Expense: "expenses",
    PaymentIntent: "payments",
    Loan: "loans",
    LoanInstallment: "installments",
    Employee: "employees",
    PayrollEvent: "payroll-events",
    PayrollRun: "payroll-runs",
    Payslip: "payslips",
    Obligation: "obligations",
    CorporateAct: "corporate-acts",
    RuleVersion: "rules",
    PurchaseOrder: "purchase-orders",
    JournalEntry: "entries",
    Site: "sites",
    CostCenter: "cost-centers",
    Account: "accounts",
    Period: "periods",
    CashCount: "cash-counts",
    Settlement: "settlements",
    RevenueRecognition: "recognitions",
    StockMove: "stock-moves",
    EquipmentUse: "equipment-uses",
}


def hit(obj, detail, amount=ZERO):
    return {
        "resource": RESOURCE.get(type(obj), ""),
        "id": str(obj.pk),
        "label": str(obj),
        "detail": detail,
        "amount": f"{amount or 0:.2f}",
    }


def note(detail, screen="", amount=ZERO):
    """A finding about the company itself, with the screen where it is solved."""
    return {"resource": "", "id": "", "label": detail, "detail": "", "amount": f"{amount:.2f}", "screen": screen}


def simple(all_, bad, detail, amount=None):
    """Most checks: a population, the subset that fails, and why."""
    return all_.count(), [
        hit(o, detail(o) if callable(detail) else detail, getattr(o, amount) if amount else ZERO) for o in bad[:200]
    ]


def without_support(qs, purpose=None):
    label = qs.model._meta.label_lower
    links = AttachmentLink.objects.filter(model=label)
    if purpose:
        links = links.filter(purpose=purpose)
    return qs.exclude(pk__in=links.values("object_id"))


FISCAL_LABELS = {
    "regime": "régimen de renta",
    "vat": "responsabilidad de IVA",
    "withholding_agent": "calidad de agente retenedor",
    "self_withholding": "autorretenciones",
    "large_taxpayer": "gran contribuyente",
    "vat_period": "periodicidad del IVA",
    "accounting_group": "grupo contable",
    "statutory_auditor": "revisor fiscal",
    "beneficial_owners": "beneficiarios finales",
    "policies_approved": "políticas contables aprobadas",
    "opening_reviewed": "empalme con la contabilidad anterior",
    "legal_representative": "representante legal",
    "chamber_certificate": "certificado de Cámara",
    "access_reviewed": "firmas, permisos y suplencias",
    "compliance_program": "programa de cumplimiento",
    "exchange": "operaciones cambiarias",
    "foreign_assets": "activos en el exterior",
    "group_control": "control sobre otras empresas",
    "environmental": "registro ambiental",
    "archive_policy": "política de archivo",
}


@detector("profile")
def profile(s, arg):
    keys = arg.split(",")
    gaps = [k for k in keys if s.org.fiscal(k) == "unknown"]
    base = [
        k for k in ("legal_name", "nit", "municipality") if "legal_representative" in keys and not getattr(s.org, k)
    ]
    names = {"legal_name": "razón social", "nit": "NIT", "municipality": "municipio"}
    return len(keys), [note(f"Falta confirmar: {FISCAL_LABELS[k]}", "/ajustes/empresa") for k in gaps] + [
        note(f"Falta completar: {names[k]}", "/ajustes/empresa") for k in base
    ]


# --- Company -------------------------------------------------------------------------------------------------------
@detector("local_registry")
def local_registry(s, _):
    places = set(s.q(Invoice, posted=True).exclude(municipality="").values_list("municipality", flat=True))
    places |= set(s.q(Project).exclude(municipality="").values_list("municipality", flat=True))
    done = set(s.q(Obligation, kind="local_registry").exclude(status="open").values_list("jurisdiction", flat=True))
    done |= set(s.q(Site).exclude(local_registry="").values_list("municipality", flat=True))
    return len(places), [
        note(f"Revisa si {p} exige un registro tributario local", "/impuestos") for p in sorted(places - done)
    ]


@detector("cost_centers")
def cost_centers(s, _):
    projects = s.q(Project)
    out = [hit(p, "No tiene centro de costo") for p in projects.filter(cost_center=None)[:100]]
    if not s.q(CostCenter).exists():
        out.append(note("Crea al menos un centro de costo", "/r/cost-centers"))
    return projects.count() + s.q(Account).count(), out


@detector("opening")
def opening(s, _):
    difference = balance(s.org, "opening")
    out = (
        [note(f"La cuenta de apertura quedó con {cop(difference)}. Debe llegar a cero.", "/libros", abs(difference))]
        if difference
        else []
    )
    return 1, out + profile(s, "opening_reviewed")[1]


@detector("access")
def access(s, _):
    members = s.org.memberships.filter(active=True).select_related("user")
    old = date.today() - timedelta(days=90)
    out = [
        note(f"{m.user} no entra hace más de 90 días. Confirma si conserva el acceso.", "/ajustes/personas")
        for m in members
        if m.user.last_login and m.user.last_login.date() < old
    ]
    ending = Delegation.objects.filter(
        org=s.org, revoked=False, end__range=(date.today(), date.today() + timedelta(days=7))
    )
    out += [note(f"La suplencia de {d.receiver.user} termina el {d.end:%d/%m/%Y}", "/ajustes/personas") for d in ending]
    from modules.work.backup import last_backup

    copy = last_backup()
    if copy is None or (date.today() - copy["at"].date()).days > 30:
        out.append(note("No hay una copia de seguridad comprobada en los últimos 30 días", "/ajustes/copias"))
    return members.count(), out


@detector("due_dates")
def due_dates(s, _):
    open_ = s.q(Obligation, status__in=["open", "prepared"])
    gaps = open_.filter(Q(official_date=None) | Q(internal_date=None) | Q(responsible=""))
    return open_.count(), [hit(o, "Falta confirmar fecha oficial, fecha interna o responsable") for o in gaps[:100]]


@detector("obligation")
def obligation(s, kind):
    rows = s.q(Obligation, kind__in=kind.split(",")).filter(
        Q(end__range=s.span) | Q(end=None) | Q(internal_date__range=s.span)
    )
    out = []
    for o in rows.filter(status__in=["open", "prepared"])[:100]:
        out.append(hit(o, f"{o.get_status_display()} · {o.date_label}"))
    if not rows.exists():
        out.append(note("Registra si esta obligación aplica en este periodo y su fecha", "/impuestos"))
    return max(rows.count(), 1), out


@detector("decision")
def decision(s, arg):
    """A documented professional decision of a given kind inside the period."""
    rows = s.q(CorporateAct, kind__in=arg.split(","), date__range=s.span)
    out = [hit(a, "Falta adjuntar el soporte") for a in without_support(rows)]
    if not rows.exists():
        out.append(note("Falta documentar la decisión con su sustento y responsable", "/r/corporate-acts"))
    return max(rows.count(), 1), out


# --- Offers --------------------------------------------------------------------------------------------------------
@detector("offers_terms")
def offers_terms(s, _):
    rows = s.q(Opportunity, status="open")
    return simple(rows, rows.filter(payment_form=""), "Falta registrar cómo se paga el servicio")


@detector("offer_math")
def offer_math(s, _):
    rows = s.q(OfferVersion, status="draft")
    out = []
    for o in rows[:200]:
        t = offer_totals(o)
        if t["warnings"]:
            out.append(hit(o, t["warnings"][0], t["subtotal"]))
        elif t["subtotal"] <= 0:
            out.append(hit(o, "Todavía no tiene componentes con valor"))
    return rows.count(), out


@detector("offer_component")
def offer_component(s, kinds):
    rows, wanted = s.q(OfferVersion, status="draft"), kinds.split(",")
    names = dict(OfferLine.KINDS)
    label = " o ".join(names[k].lower() for k in wanted)
    return simple(rows, rows.exclude(lines__kind__in=wanted), f"Confirma si la oferta incluye {label}")


@detector("offer_rates")
def offer_rates(s, _):
    rows = s.q(OfferLine, offer__status="draft")
    return rows.count(), [
        hit(x.offer, f"«{x.description}» no indica la fuente de su tarifa", x.rate)
        for x in rows.filter(source="").select_related("offer")[:100]
    ]


@detector("offer_cash")
def offer_cash(s, _):
    rows = s.q(OfferVersion, status__in=["draft", "approved"])
    return simple(
        rows,
        rows.exclude(lines__kind="financing"),
        "Simula qué pasa si el cliente paga tarde y agrega la financiación si hace falta",
    )


@detector("requirements")
def requirements(s, kinds):
    rows, wanted = s.q(Opportunity, status="open"), kinds.split(",")
    out = [
        hit(o, f"Pendiente: {r.get('name', '')}")
        for o in rows
        for r in o.requirements
        if r.get("kind") in wanted and not r.get("done")
    ]
    return rows.count(), out


@detector("indexes")
def indexes(s, _):
    rows = [o for o in s.q(Opportunity, status="open") if o.financials]
    return len(rows), [
        hit(o, f"{i['name']}: {i['note']}") for o in rows for i in liquidity_indexes(o.financials) if i["note"]
    ]


# --- Contracts -----------------------------------------------------------------------------------------------------
LIVE = ["planned", "active", "suspended"]


@detector("contract_card")
def contract_card(s, _):
    rows = s.q(Project, status__in=LIVE)
    bad = rows.filter(
        Q(contract_number="") | Q(municipality="") | Q(start=None) | Q(end=None) | ~Q(changes__status="approved")
    ).distinct()
    return simple(rows, bad, "Falta número, municipio, plazo o el contrato firmado")


@detector("project_budget")
def project_budget(s, _):
    rows = list(s.q(Project, status__in=LIVE))
    return len(rows), [
        hit(p, "No tiene presupuesto o dirección asignada")
        for p in rows
        if not p.budget.get("total_cost") or not p.director_id
    ]


@detector("milestones")
def milestones(s, _):
    rows = s.q(Project, status="active")
    out = [hit(p, "No tiene hitos de entrega y cobro") for p in rows.filter(milestones=None)]
    soon = s.q(Milestone, done_at=None, due_date__lte=date.today() + timedelta(days=15), project__status="active")
    return rows.count(), out + [hit(m, f"Vence el {m.due_date:%d/%m/%Y}") for m in soon]


@detector("guarantee_terms")
def guarantee_terms(s, _):
    rows = s.q(Project, guarantee_rate__gt=0)
    return simple(rows, rows.filter(guarantee_terms=""), "Retiene garantía, pero falta la condición para devolverla")


@detector("policies")
def policies(s, _):
    rows = s.q(Policy).exclude(project__status="settled")
    limit = date.today() + timedelta(days=SOON)
    return simple(rows, rows.filter(end__lte=limit), lambda p: f"Vence el {p.end:%d/%m/%Y}", "insured_value")


@detector("changes_unsigned")
def changes_unsigned(s, _):
    rows = s.q(ContractVersion)
    return simple(rows, rows.filter(status="draft"), "Todavía no está firmado. No cuenta para cobrar.", "value")


@detector("advance_basis")
def advance_basis(s, _):
    rows = s.q(Advance, nature__in=["advance", "prepayment", "deposit"])
    return simple(
        rows, without_support(rows), "Adjunta la cláusula o el concepto que define qué clase de recurso es", "amount"
    )


@detector("advances_unposted")
def advances_unposted(s, _):
    rows = s.q(Advance)
    return simple(rows, rows.filter(posted=False), "Falta registrarlo en los libros", "amount")


@detector("advance_funds")
def advance_funds(s, _):
    rows = s.q(Advance, nature="advance", posted=True, applied__lt=F("amount"))
    own = set(s.q(BankAccount, kind="restricted").values_list("project", flat=True))
    return rows.count(), [
        hit(a, "No tiene una cuenta separada registrada. Confirma si el contrato la exige.", a.balance)
        for a in rows
        if a.project_id not in own
    ]


@detector("advance_amortization")
def advance_amortization(s, _):
    rows = s.q(ProgressClaim, project__advance_rate__gt=0).exclude(status="rejected")
    return simple(
        rows, rows.filter(advance_amount=0), "El contrato pide descontar anticipo y esta acta no lo hace", "subtotal"
    )


# --- Execution -----------------------------------------------------------------------------------------------------
@detector("time_unapproved")
def time_unapproved(s, _):
    rows = s.q(TimeEntry, week__range=s.span)
    return simple(rows, rows.filter(approved=False), "Horas sin aprobar")


@detector("staff")
def staff(s, _):
    rows = s.q(StaffAssignment, project__status="active")
    return simple(rows, rows.filter(authorized=False), "El cliente no ha autorizado a esta persona")


@detector("claims_math")
def claims_math(s, _):
    rows = s.q(ProgressClaim).exclude(status="rejected")
    out = []
    for c in rows.select_related("project"):
        check = claim_check(c)
        if check["excess"]:
            out.append(hit(c, f"Supera el contrato por {cop(check['excess'])}", check["excess"]))
    return rows.count(), out


@detector("deliverables")
def deliverables(s, _):
    rows = s.q(Milestone, project__status="active")
    bad = rows.filter(accepted_at=None).filter(Q(done_at__isnull=False) | Q(due_date__lt=date.today()))
    return simple(
        rows, bad, lambda m: m.observations or ("Entregado, falta la aceptación" if m.done_at else "Está atrasado")
    )


@detector("acceptance")
def acceptance(s, _):
    rows = s.q(ProgressClaim, status__in=["review", "approved", "accepted"])
    return simple(
        rows,
        rows.exclude(status="accepted"),
        lambda c: f"{c.get_status_display()}. Falta la aceptación del cliente.",
        "subtotal",
    )


@detector("reimbursables")
def reimbursables(s, _):
    rows = s.q(Expense, reimbursable=True)
    return simple(
        rows,
        without_support(rows) | rows.exclude(status="approved"),
        "Gasto reembolsable sin soporte o sin aprobación",
        "amount",
    )


@detector("cost_to_complete")
def cost_to_complete(s, _):
    rows = s.q(Project, status="active")
    return simple(rows, rows.filter(estimate_to_complete=None), "Falta estimar cuánto cuesta terminar")


@detector("measures_gap")
def measures_gap(s, _):
    rows, out = s.q(Project, status__in=["active", "finished"]), []
    for p in rows:
        m = {x["key"]: x["value"] for x in financials(p, s.end)["measures"]}
        if m["accepted"] > m["billed"]:
            out.append(
                hit(p, f"Hay {cop(m['accepted'] - m['billed'])} aceptados sin facturar", m["accepted"] - m["billed"])
            )
        elif m["recognized"] != m["billed"]:
            out.append(
                hit(
                    p,
                    f"El ingreso en libros y lo facturado difieren en {cop(abs(m['recognized'] - m['billed']))}",
                    abs(m["recognized"] - m["billed"]),
                )
            )
    return rows.count(), out


@detector("recognition")
def recognition(s, _):
    rows, out = s.q(Project, status="active"), []
    for p in rows:
        m = {x["key"]: x["value"] for x in financials(p, s.end)["measures"]}
        if m["executed"] > m["recognized"]:
            out.append(
                hit(
                    p,
                    f"Hay {cop(m['executed'] - m['recognized'])} ejecutados sin ingreso en los libros",
                    m["executed"] - m["recognized"],
                )
            )
    return rows.count(), out


@detector("onerous")
def onerous(s, _):
    rows, out = s.q(Project, status="active").exclude(estimate_to_complete=None), []
    for p in rows:
        c = financials(p, s.end)
        if c["contract"]["current"] and c["cost"]["final"] > c["contract"]["current"]:
            loss = c["cost"]["final"] - c["contract"]["current"]
            out.append(hit(p, f"Terminarlo costaría {cop(loss)} más que el contrato", loss))
    return rows.count(), out


@detector("client_file")
def client_file(s, channel):
    rows = s.q(ContractDocument)
    if channel != "all":
        rows = rows.filter(channel=channel)
    return simple(rows, rows.exclude(status="accepted"), lambda d: d.rejection or d.get_status_display())


@detector("contributions_certificate")
def contributions_certificate(s, _):
    projects = s.q(Project, status="active", party__is_public=True)
    ok = s.q(ContractDocument, name__icontains="aportes", status__in=["ready", "filed", "accepted"]).values("project")
    return simple(projects, projects.exclude(pk__in=ok), "Falta la certificación de aportes en el expediente")


@detector("stamps")
def stamps(s, _):
    rows = s.q(Deduction, kind="stamp")
    return simple(rows, without_support(rows), "Pide al pagador la liquidación y el comprobante", "amount")


@detector("venture_members")
def venture_members(s, _):
    rows = s.q(JointVenture, status="active")
    out = [
        hit(v, "Las participaciones no suman 100 %")
        for v in rows
        if sum((m.percent for m in v.members.all()), ZERO) != 100
    ]
    return rows.count(), out


@detector("venture_protocol")
def venture_protocol(s, _):
    rows = s.q(JointVenture, status="active")
    return simple(
        rows,
        rows.filter(Q(nit="") | Q(invoicing_mode="") | Q(representative="")),
        "Falta NIT, representante o quién factura",
    )


@detector("venture_reports")
def venture_reports(s, arg):
    rows = s.q(VentureReport, date__range=s.span)
    if arg == "balances":
        bad = [r for r in rows if r.contributions != r.contributions_books]
        return rows.count(), [
            hit(r, "Los aportes no coinciden con nuestros libros", abs(r.contributions - r.contributions_books))
            for r in bad
        ]
    return simple(
        rows, rows.filter(Q(certified=False) | Q(posted=False)), "Falta la certificación o el registro de nuestra parte"
    )


@detector("venture_settle")
def venture_settle(s, _):
    rows = s.q(JointVenture, project__status__in=["finished", "settled"])
    return simple(rows, rows.exclude(status="settled"), "El contrato terminó y el acuerdo sigue sin liquidar")


# --- Laboratory ----------------------------------------------------------------------------------------------------
OPEN_ORDERS = ["open", "field", "lab", "reported"]


@detector("order_payer")
def order_payer(s, _):
    rows = s.q(ServiceOrder, status__in=OPEN_ORDERS)
    bad = rows.filter(Q(kind="related") & Q(contract_ref="") | Q(kind="external") & Q(approval_evidence=""))
    return simple(rows, bad, "Falta la constancia de quién contrató y quién paga")


@detector("order_links")
def order_links(s, _):
    rows = s.q(ServiceOrder, status__in=["field", "lab", "reported"])
    return simple(rows, rows.filter(Q(samples=None) | Q(items=None)).distinct(), "Le faltan muestras o conceptos")


@detector("quotes")
def quotes(s, _):
    rows = s.q(LabQuote, status="draft")
    return simple(rows, rows, "Está en borrador. Confirma puntos, muestras y conceptos.")


@detector("order_prices")
def order_prices(s, _):
    rows = s.q(ServiceItem, order__kind="external", order__status__in=OPEN_ORDERS)
    return simple(rows, rows.filter(package=None, price=0), "No tiene precio ni está incluido en un paquete")


@detector("quote_scope")
def quote_scope(s, water):
    rows = s.q(LabQuoteLine, quote__status="draft")
    if water:
        rows = rows.filter(quote__water_type=water)
    return simple(rows, rows.filter(capability__in=["unknown", "no"]), "Calidad debe confirmar el alcance")


@detector("outsourcing")
def outsourcing(s, _):
    rows = s.q(ServiceOrder, items__outsourced__gt=0, status__in=OPEN_ORDERS).distinct()
    ok = s.q(PurchaseOrder).exclude(order=None).values("order")
    return simple(rows, rows.exclude(pk__in=ok), "Envía trabajo a un tercero sin orden de compra")


@detector("campaign_budget")
def campaign_budget(s, _):
    rows = s.q(Campaign, done=False)
    return simple(rows, rows.filter(budget=None), "Falta presupuestar la salida")


@detector("order_conditions")
def order_conditions(s, _):
    rows = s.q(LabQuote).exclude(status="replaced")
    return simple(rows, rows.filter(conditions=""), "Faltan condiciones de urgencia, reprogramación y repetición")


@detector("field_advances")
def field_advances(s, _):
    rows = s.q(Advance, nature="employee", posted=True)
    return simple(
        rows, rows.filter(applied__lt=F("amount")), lambda a: f"Faltan {cop(a.balance)} por legalizar", "balance"
    )


@detector("samples_custody")
def samples_custody(s, _):
    rows = s.q(Sample, order__status__in=OPEN_ORDERS)
    return simple(rows, rows.filter(Q(campaign=None) | Q(campaign__custody="")), "Sin cadena de custodia vinculada")


@detector("samples_exceptions")
def samples_exceptions(s, _):
    rows = s.q(Sample, order__status__in=OPEN_ORDERS)
    return simple(
        rows,
        rows.filter(status__in=["rejected", "missing"], decision=""),
        lambda x: f"{x.get_status_display()}: {x.exception}. Falta decidir.",
    )


@detector("items_mismatch")
def items_mismatch(s, _):
    rows = s.q(ServiceItem, order__status__in=["lab", "reported"])
    bad = rows.exclude(authorized=F("reported")) | rows.filter(reported__gt=F("processed") + F("outsourced"))
    return simple(rows, bad.distinct(), "Lo autorizado, procesado y reportado no coincide")


@detector("quality_cost")
def quality_cost(s, _):
    rows = s.q(Occurrence, kind__in=["control", "repeat"])
    return simple(rows, rows.filter(cost=None), "Falta su costo interno")


@detector("occurrence_decision")
def occurrence_decision(s, _):
    rows = s.q(Occurrence)
    return simple(
        rows, rows.filter(decision="pending"), "Indica si la empresa asume el costo o si el cliente aprobó el cobro"
    )


@detector("third_party_invoices")
def third_party_invoices(s, _):
    rows = s.q(Accrual).exclude(order=None)
    pending = s.q(OrderCost, category="third", amount=None)
    n, out = simple(rows, rows.filter(status="open"), "El tercero todavía no ha facturado", "amount")
    return n + pending.count(), out + [
        hit(c.order, f"Falta el valor de «{c.description}»") for c in pending.select_related("order")
    ]


@detector("reports_undelivered")
def reports_undelivered(s, _):
    rows = s.q(ReportVersion).exclude(status="replaced")
    return simple(rows, rows.filter(delivered_at=None), "Falta autorizarlo o registrar la entrega")


def _unbilled(s):
    orders = s.q(ServiceOrder, status__in=["reported"]).exclude(kind="internal")
    return orders, [(o, sum((r["amount"] for r in billing_rows(o)), ZERO)) for o in orders]


@detector("orders_unbilled")
def orders_unbilled(s, _):
    orders, rows = _unbilled(s)
    return orders.count(), [hit(o, f"Quedan {cop(v)} por cobrar", v) for o, v in rows if v > 0]


@detector("internal_transfer")
def internal_transfer(s, _):
    rows = s.q(ServiceOrder, kind="internal")
    out = []
    for o in rows:
        c = order_costs(o)
        if c["to_transfer"]:
            out.append(hit(o, f"Faltan {cop(c['to_transfer'])} por llevar al proyecto", c["to_transfer"]))
    return rows.count(), out


@detector("lab_exceptions")
def lab_exceptions(s, _):
    n, out = orders_unbilled(s, "")
    n2, more = items_mismatch(s, "")
    odd = s.q(Invoice, posted=True, claim=None, project=None, order=None).exclude(vat_basis="Saldo de apertura")
    return n + n2 + odd.count(), out + more + [
        hit(i, "No indica qué orden o proyecto la sustenta", i.subtotal) for i in odd[:50]
    ]


# --- Supplies and equipment ----------------------------------------------------------------------------------------
@detector("lots")
def lots(s, _):
    rows = s.q(StockLot, quantity__gt=0)
    return simple(
        rows,
        rows.filter(Q(supplier=None) | Q(expires=None)),
        "Le falta proveedor o fecha de vencimiento, si aplica",
        "value",
    )


@detector("units")
def units(s, _):
    rows = s.q(Item, active=True)
    return simple(
        rows,
        rows.exclude(purchase_unit="").exclude(purchase_unit=F("unit")).filter(factor=1),
        "Compra y uso tienen unidades distintas y falta la conversión",
    )


@detector("stock_review")
def stock_review(s, _):
    rows, out, limit = s.q(Item, active=True), [], date.today() + timedelta(days=SOON)
    for i in rows.annotate(q=Sum("lots__quantity")):
        if (i.q or 0) < i.minimum:
            out.append(hit(i, "Está por debajo de la existencia mínima"))
    out += [
        hit(x, f"Vence el {x.expires:%d/%m/%Y}", x.value) for x in s.q(StockLot, quantity__gt=0, expires__lte=limit)
    ]
    out += [hit(c, "Conteo con diferencia por aprobar") for c in s.q(StockCount, status="pending")]
    if rows.exists() and not s.q(StockCount, date__range=s.span).exists():
        out.append(note("No hay un conteo físico en este periodo", "/r/stock-counts"))
    return rows.count(), out


@detector("expired")
def expired(s, _):
    rows = s.q(StockLot)
    return simple(
        rows, rows.filter(quantity__gt=0, expires__lt=date.today()), "Está vencido y sigue en existencia", "value"
    )


@detector("equipment_card")
def equipment_card(s, _):
    rows = s.q(Equipment).exclude(status="retired")
    bad = rows.filter(Q(custodian="") | Q(location="") | Q(available_from=None) | Q(ownership="own", cost=0))
    return simple(rows, bad, "Falta responsable, ubicación, fecha de uso o costo")


@detector("maintenance")
def maintenance(s, kinds):
    rows = s.q(Maintenance)
    rows = rows.filter(kind__in=kinds.split(",")) if kinds else rows.exclude(equipment=None)
    limit = date.today() + timedelta(days=SOON)
    bad = rows.filter(Q(done_at=None, due_date__lte=limit) | Q(done_at__isnull=False, certificate=""))
    return simple(
        rows,
        bad,
        lambda m: "Falta el certificado" if m.done_at else f"Programado para el {m.due_date:%d/%m/%Y}",
        "budget",
    )


@detector("waste")
def waste(s, _):
    rows = s.q(WasteRecord)
    return simple(
        rows, rows.filter(Q(manifest="") | Q(certificate="") | Q(bill=None)), "Falta manifiesto, certificado o factura"
    )


# --- Lab cost ------------------------------------------------------------------------------------------------------
@detector("order_cost_gaps")
def order_cost_gaps(s, _):
    rows = s.q(ServiceOrder, status="reported")
    out = []
    for o in rows:
        missing = {"field", "staff", "supplies"} - set(o.costs.exclude(amount=None).values_list("category", flat=True))
        if missing:
            out.append(
                hit(
                    o,
                    "Faltan costos de "
                    + ", ".join(dict(field="campo", staff="personal", supplies="insumos")[m] for m in sorted(missing)),
                )
            )
    return rows.count(), out


@detector("shared_costs")
def shared_costs(s, _):
    from modules.lab.models import AllocationBatch

    rows = s.q(Campaign, done=True)
    done = set(s.q(AllocationBatch).values_list("source_key", flat=True))
    return rows.count(), [
        hit(c, "Falta repartir el costo de la ruta entre sus órdenes")
        for c in rows
        if f"campaign:{c.pk}" not in done and c.orders.count() > 1
    ]


@detector("equipment_cost")
def equipment_cost(s, _):
    rows = s.q(Equipment, status="active")
    out = [hit(e, "No tiene costo por hora") for e in rows.filter(hourly_cost=0)]
    idle = s.q(EquipmentUse, order=None, date__range=s.span).values("equipment").annotate(h=Sum("hours"))
    names = {e.pk: e for e in rows}
    return rows.count(), out + [
        hit(names[r["equipment"]], f"Estuvo ocioso {r['h'].normalize():f} horas")
        for r in idle
        if r["equipment"] in names
    ]


@detector("order_variance")
def order_variance(s, _):
    rows = s.q(ServiceOrder, date__range=s.span).exclude(budget=None)
    out = []
    for o in rows:
        v = order_costs(o)["variance"]
        if v and v > 0:
            out.append(hit(o, f"Costó {cop(v)} más de lo previsto", v))
    return rows.count(), out


@detector("lab_margin")
def lab_margin(s, _):
    rows = s.q(ServiceOrder, date__range=s.span).exclude(status="cancelled")
    out = [
        hit(o, c["margin_note"]) for o in rows if (c := order_costs(o))["kind"] != "internal" and c["margin"] is None
    ]
    return rows.count(), out


@detector("orders_loss")
def orders_loss(s, _):
    rows = s.q(ServiceOrder, date__range=s.span).exclude(kind="internal")
    out = [
        hit(o, f"Perdió {cop(-c['result'])}", -c["result"])
        for o in rows
        if (c := order_costs(o))["result"] is not None and c["result"] < 0
    ]
    return rows.count(), out


# --- Sales ---------------------------------------------------------------------------------------------------------
def _draft_invoices(s):
    return s.q(Invoice, prep_status__in=["draft", "ready"])


@detector("invoice_data")
def invoice_data(s, fields):
    rows, bad = _draft_invoices(s), Q()
    empties = {
        "operation_date": Q(operation_date=None),
        "vat_basis": Q(vat_basis=""),
        "municipality": Q(municipality=""),
        "party": Q(party__email="") & Q(party__portal=""),
        "origin": Q(project=None, order=None),
    }
    text = {
        "operation_date": "falta la fecha del servicio",
        "vat_basis": "falta el sustento del IVA",
        "municipality": "falta el municipio",
        "party": "falta el correo o portal del cliente",
        "origin": "falta la orden o el proyecto",
    }
    for f in fields.split(","):
        bad |= empties[f]
    return simple(rows, rows.filter(bad), "Revisa: " + ", ".join(text[f] for f in fields.split(",")), "total")


@detector("invoice_lab_vat")
def invoice_lab_vat(s, _):
    rows = _draft_invoices(s).exclude(order=None)
    return simple(rows, rows.filter(vat_basis=""), "Documenta el tratamiento del servicio de análisis", "total")


@detector("invoice_withholding")
def invoice_withholding(s, _):
    rows = _draft_invoices(s).filter(party__withholding_agent__in=["yes", "unknown"])
    ok = s.q(Deduction, kind__endswith="withholding").values("invoice")
    return simple(rows, rows.exclude(pk__in=ok), "Define la retención esperada o confirma que no aplica", "total")


@detector("invoices_state")
def invoices_state(s, arg):
    rows = s.q(Invoice).exclude(prep_status="void")
    issued = rows.filter(prep_status="issued").exclude(vat_basis="Saldo de apertura")
    checks = {
        "to_issue": (rows, rows.filter(prep_status__in=["draft", "ready"]), "Está sin emitir"),
        "fiscal": (
            issued,
            issued.filter(fiscal_status__in=["none", "sent", "unknown", "rejected"]),
            "Falta confirmar la validación",
        ),
        "delivery": (issued, issued.filter(delivered_at=None), "Falta registrar la entrega al cliente"),
        "filing": (issued, issued.filter(filing_status="none"), "Falta radicarla"),
        "returned": (issued, issued.filter(filing_status="returned"), "El cliente la devolvió"),
        "contingency": (issued, issued.filter(fiscal_status="contingency"), "Falta transmitirla tras la contingencia"),
        "unposted": (issued, issued.filter(posted=False), "Falta registrarla en los libros"),
    }
    everything, bad, why = checks[arg]
    return simple(everything, bad, why, "total")


@detector("notes")
def notes(s, _):
    from modules.finance.models import Note

    rows = s.q(Note)
    return rows.count(), [
        hit(n.invoice or n.bill, f"La nota {n.number} está sin contabilizar", n.total)
        for n in rows.filter(posted=False)
    ]


# --- Receivables ---------------------------------------------------------------------------------------------------
def _open_invoices(s):
    return s.q(Invoice, posted=True, settled__lt=F("total"))


@detector("overdue")
def overdue(s, _):
    rows = _open_invoices(s)
    out = [
        hit(i, f"{(date.today() - i.due_date).days} días de mora" + (" · en disputa" if i.dispute else ""), i.balance)
        for i in rows.filter(due_date__lt=date.today()).select_related("party")
    ]
    return rows.count(), out


@detector("collection")
def collection(s, _):
    rows = _open_invoices(s)
    bad = rows.filter(due_date__lt=date.today(), next_action="") | rows.filter(filing_status="returned", next_action="")
    return simple(rows, bad, "Registra la próxima gestión y quién la hace", "balance")


@detector("expected_cash")
def expected_cash(s, _):
    rows = _open_invoices(s)
    out = [
        hit(i, f"Se esperaban {cop(i.expected_cash)} más", i.expected_cash)
        for i in rows.filter(settled__gt=0)
        if i.expected_cash > 0
    ]
    return s.q(Settlement, direction="in").count(), out


@detector("deduction_support")
def deduction_support(s, _):
    rows = s.q(Deduction)
    bad = rows.filter(Q(kind="municipal_withholding", municipality="") | Q(kind="other"))
    return simple(rows, bad, "Falta el municipio o precisar qué descuento es", "amount")


@detector("bank_open")
def bank_open(s, arg):
    rows = s.q(BankLine)
    bad = rows.exclude(status="matched")
    if arg == "in":
        rows, bad = rows.filter(amount__gt=0), bad.filter(amount__gt=0)
    elif arg == "unidentified":
        bad = bad.filter(amount__gt=0, date__lt=date.today() - timedelta(days=7)) | rows.filter(
            classification="unidentified"
        )
    elif arg == "card":
        rows, bad = rows.filter(bank_account__kind="card"), bad.filter(bank_account__kind="card")
    return simple(rows, bad, "Falta explicar este movimiento", "remaining")


@detector("customer_certificates")
def customer_certificates(s, _):
    rows = s.q(Deduction, applied=True, kind__endswith="withholding")
    return simple(rows, rows.filter(certificate=False), "Pide el certificado al cliente", "amount")


@detector("guarantees_due")
def guarantees_due(s, _):
    rows = s.q(Deduction, kind="contract_guarantee", applied=True, released__lt=F("amount"))
    bad = rows.filter(
        Q(release_date__lte=date.today())
        | Q(invoice__project__status__in=["finished", "settled"])
        | Q(release_date=None, release_condition="")
    )
    return simple(rows, bad, "Ya se puede reclamar o falta la condición de devolución", "amount")


@detector("assignments")
def assignments(s, _):
    rows = s.q(FiscalEvent, kind="assignment")
    return rows.count(), [
        hit(e.invoice, "Concilia desembolso, comisión y recurso de la cesión", e.invoice.total)
        for e in rows.filter(invoice__settled=0).select_related("invoice")
    ]


@detector("impairment")
def impairment(s, _):
    rows = _open_invoices(s)
    return simple(
        rows,
        rows.filter(due_date__lt=date.today() - timedelta(days=90)),
        "Lleva más de 90 días de mora. Evalúa el deterioro.",
        "balance",
    )


# --- Purchases -----------------------------------------------------------------------------------------------------
@detector("suppliers")
def suppliers(s, _):
    rows = s.q(Party, is_supplier=True, active=True)
    out = [
        hit(p, "Falta confirmar si está obligado a facturar o su actividad")
        for p in rows.filter(Q(must_invoice="unknown") | Q(activity=""))[:100]
    ]
    return rows.count(), out + [
        hit(a, "Confirma la cuenta por un canal conocido") for a in s.q(BankAccountVersion, status="pending")
    ]


@detector("documents")
def documents(s, _):
    rows = s.q(Document)
    return simple(
        rows, rows.filter(status__in=["review", "compare", "conflict"]), lambda d: d.get_status_display(), "total"
    )


@detector("bills")
def bills(s, arg):
    rows = s.q(Bill).exclude(status="reversed")
    open_ = rows.exclude(status="posted")
    acked = lambda kind: s.q(FiscalEvent, kind=kind).values("bill")  # noqa: E731
    credit = rows.filter(status="posted", support_type="invoice", due_date__gt=F("date")).exclude(
        support_reason="Saldo de apertura"
    )
    checks = {
        "conformity": (
            rows,
            without_support(open_, "conformity")
            | rows.filter(status="posted", purchase_order=None, no_order_reason="", supplier__must_invoice="yes"),
            "Falta la conformidad o el motivo de comprar sin orden",
        ),
        "acks": (
            credit,
            credit.exclude(pk__in=acked("receipt_ack")) | credit.exclude(pk__in=acked("goods_ack")),
            "Registra el acuse de la factura y el recibo del bien o servicio",
        ),
        "disputes": (rows, rows.exclude(dispute=""), "Tiene un reclamo abierto"),
        "must_invoice": (
            rows,
            rows.filter(supplier__must_invoice="unknown").exclude(support_type="invoice"),
            "Define si el proveedor está obligado a facturar",
        ),
        "support_document": (
            rows,
            without_support(rows.filter(support_type="support_document")),
            "Falta el documento soporte validado",
        ),
        "contractors": (
            rows,
            without_support(rows.filter(supplier__must_invoice="no", status__in=["draft", "review"]), "contributions"),
            "Adjunta la planilla de aportes si es exigible",
        ),
        "withholding": (
            open_,
            open_.filter(withholding=0, withholding_support=""),
            "Calcula la retención o indica por qué no aplica",
        ),
        "unposted": (rows, open_, "Falta revisarlo y contabilizarlo"),
        "vat": (
            rows,
            rows.filter(vat__gt=0, vat_deductible=False, status__in=["draft", "review", "returned"]),
            "Define si el IVA se puede descontar",
        ),
        "foreign": (
            rows.filter(Q(supplier__foreign=True) | Q(support_type="foreign")),
            without_support(rows.filter(Q(supplier__foreign=True) | Q(support_type="foreign"))),
            "Reúne soporte, moneda, impuestos y retención",
        ),
    }
    everything, bad, why = checks[arg]
    return simple(everything, bad.distinct(), why, "total")


@detector("supplier_advances")
def supplier_advances(s, _):
    rows = s.q(Advance, nature="supplier", posted=True)
    return simple(
        rows, rows.filter(applied__lt=F("amount")), lambda a: f"Quedan {cop(a.balance)} por cruzar", "balance"
    )


# --- Payments ------------------------------------------------------------------------------------------------------
@detector("payables_due")
def payables_due(s, _):
    rows = s.q(Bill, status="posted", settled__lt=F("total") - F("withholding"))
    limit = date.today() + timedelta(days=7)
    out = [
        hit(b, f"Vence el {b.due_date:%d/%m/%Y}", b.balance)
        for b in rows.filter(due_date__lte=limit).select_related("supplier")
    ]
    out += [
        hit(q, f"Cuota del {q.due_date:%d/%m/%Y}", q.total)
        for q in s.q(LoanInstallment, paid=False, due_date__lte=limit).select_related("loan")
    ]
    return rows.count(), out


@detector("payments")
def payments(s, arg):
    from modules.finance.services import payment_alerts

    rows = s.q(PaymentIntent)
    if arg == "alerts":
        live = rows.filter(status__in=["prepared", "approved"])
        return live.count(), [hit(p, a[0], p.amount) for p in live if (a := payment_alerts(p))]
    states = {"approval": ["prepared"], "unconfirmed": ["sent", "unknown"], "returned": ["returned"]}[arg]
    return simple(rows, rows.filter(status__in=states), lambda p: p.get_status_display(), "amount")


@detector("bank_balance")
def bank_balance(s, _):
    from modules.finance.bank import reconciliation

    rows = s.q(BankAccount, active=True).exclude(ledger_account=None)
    out = []
    for b in rows:
        r = reconciliation(b, s.end)
        if r["statement"] is None:
            out.append(hit(b, "No hay un extracto con saldo final para este periodo"))
        elif r["difference"]:
            out.append(
                hit(b, f"El extracto y los libros difieren en {cop(abs(r['difference']))}", abs(r["difference"]))
            )
    return rows.count(), out


@detector("cash_count")
def cash_count(s, _):
    held = balance(s.org, "petty_cash", s.end)
    out = (
        [note("Falta el arqueo de caja menor de este periodo", "/r/cash-counts", held)]
        if held and not s.q(CashCount, date__range=s.span).exists()
        else []
    )
    pending = s.q(Expense, status__in=["draft", "review"])
    return 1 + pending.count(), out + [hit(e, "Gasto por legalizar", e.amount) for e in pending]


@detector("loans")
def loans(s, _):
    rows = s.q(Loan)
    late = s.q(LoanInstallment, paid=False, due_date__lt=date.today())
    out = [hit(x, "No tiene cuotas registradas", x.principal) for x in rows.filter(installments=None)]
    return rows.count(), out + [hit(q, "Cuota vencida sin conciliar", q.total) for q in late]


@detector("suppliers_statement")
def suppliers_statement(s, _):
    rows = s.q(Bill, status="posted").exclude(support_reason="Saldo de apertura")
    twins = rows.values("supplier", "total", "date").annotate(n=Count("id")).filter(n__gt=1)
    out = [
        hit(b, "Mismo proveedor, fecha y valor que otra factura", b.total)
        for t in twins
        for b in rows.filter(supplier=t["supplier"], total=t["total"], date=t["date"])
    ]
    return rows.count(), out + [hit(b, b.dispute, b.balance) for b in rows.exclude(dispute="")]


# --- People --------------------------------------------------------------------------------------------------------
@detector("employees")
def employees(s, _):
    rows = s.q(Employee, end=None)
    bad = rows.filter(Q(health_provider="") | Q(pension_fund="") | Q(severance_fund="") | Q(cost_center=None))
    return simple(rows, bad, "Falta una afiliación o el centro de costo")


@detector("payroll_events")
def payroll_events(s, kinds):
    rows = s.q(PayrollEvent, date__range=s.span)
    if kinds:
        rows = rows.filter(kind__in=kinds.split(","))
    return simple(rows, rows.filter(approved=False), "Novedad sin aprobar", "amount")


@detector("payroll_stage")
def payroll_stage(s, stage):
    if not s.q(Employee, start__lte=s.end).exists():
        return 0, []
    run = s.q(PayrollRun, kind="monthly", year=s.end.year, month=s.end.month).first()
    if run is None:
        return 1, [note("Falta crear la nómina del mes", "/nomina")]
    ok = {
        "simulated": run.status != "draft",
        "approved": run.status in ("approved", "posted"),
        "posted": run.status == "posted",
        "pila": bool(run.pila_receipt),
        "electronic": bool(run.electronic_receipt),
    }[stage]
    text = {
        "simulated": "Falta simular la nómina",
        "approved": "Falta aprobarla",
        "posted": "Falta contabilizarla",
        "pila": "Falta registrar la planilla de aportes pagada",
        "electronic": "Falta el soporte de nómina electrónica",
    }[stage]
    if stage == "posted" and ok:
        paid = s.q(
            PaymentIntent, source_model="payroll.payrollrun", source_id=run.pk, status__in=["confirmed", "reconciled"]
        ).values("party")
        waiting = run.slips.filter(net__gt=0).exclude(employee__party__in=paid)
        return run.slips.count(), [
            hit(p, "Falta pagar o entregar el desprendible", p.net) for p in waiting | run.slips.filter(delivered=False)
        ]
    return 1, [] if ok else [hit(run, text)]


@detector("benefits")
def benefits(s, _):
    rows, out = s.q(Employee, start__lte=s.end), []
    runs = s.q(PayrollRun, status="posted", year=s.end.year, month=s.end.month)
    if rows.exists() and not runs.exists():
        out.append(note("Las prestaciones del mes se registran al contabilizar la nómina", "/nomina"))
    return rows.count(), out


@detector("absences")
def absences(s, _):
    rows = s.q(PayrollEvent, kind__in=["sick", "leave"], approved=True)
    return simple(rows, rows.filter(kind="sick", recovered=False), "Falta el recobro de esta incapacidad", "amount")


@detector("exits")
def exits(s, _):
    rows = s.q(Employee).exclude(end=None)
    acts = without_support(rows.filter(end__lte=date.today()), "settlement")
    return simple(rows, acts, "Adjunta la liquidación final y el reporte de retiro")


# --- Close and integrity -------------------------------------------------------------------------------------------
@detector("cutoff")
def cutoff(s, _):
    rows = s.q(PurchaseOrder, status="received")
    billed = s.q(Bill, status="posted").exclude(purchase_order=None).values("purchase_order")
    received = rows.exclude(pk__in=billed)
    open_ = s.q(Bill, date__range=s.span).exclude(status__in=["posted", "reversed"])
    out = [hit(p, "Se recibió y no hay factura. Registra el costo estimado.", p.amount) for p in received]
    return rows.count() + open_.count() + 1, out + [hit(b, "Factura del mes sin contabilizar", b.total) for b in open_]


@detector("integrity")
def integrity(s, _):
    n, out = 0, []
    for check in (unbalanced, control_accounts, unposted_documents, impossible_balances):
        count, bad = check(s, "")
        n, out = n + count, out + bad
    return n, out


@detector("unbalanced")
def unbalanced(s, _):
    rows = s.q(JournalEntry)
    bad = rows.annotate(d=Sum("lines__debit"), c=Sum("lines__credit")).exclude(d=F("c"))
    strange = rows.filter(~Q(date__year=F("period__year")) | ~Q(date__month=F("period__month")))
    return rows.count(), [hit(e, "El asiento no cuadra") for e in bad] + [
        hit(e, "La fecha no corresponde a su mes") for e in strange
    ]


@detector("control_accounts")
def control_accounts(s, _):
    """Subledgers against their control accounts, as of now."""
    total = lambda rows: sum(rows, ZERO)  # noqa: E731
    adv = s.q(Advance, posted=True)
    venture = JournalLine.objects.filter(org=s.org, account__semantic="customers", party=None).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    pairs = [
        (
            "Clientes",
            "customers",
            total(i.balance for i in s.q(Invoice, posted=True)) + (venture["d"] or ZERO) - (venture["c"] or ZERO),
        ),
        ("Anticipos de clientes", "customer_advances", total(a.balance for a in adv if a.received)),
        (
            "Garantías retenidas",
            "guarantees",
            total(d.amount - d.released for d in s.q(Deduction, kind="contract_guarantee", applied=True)),
        ),
        ("Inventario", "inventory", s.q(StockLot).aggregate(v=Sum("value"))["v"] or ZERO),
        ("Depreciación", "accumulated_depreciation", -(s.q(DepreciationRun).aggregate(v=Sum("total"))["v"] or ZERO)),
    ]
    out = []
    for label, semantic, detail in pairs:
        books = balance(s.org, semantic)
        if books != detail:
            out.append(
                note(
                    f"{label}: los libros dicen {cop(books)} y el detalle suma {cop(detail)}",
                    "/libros",
                    abs(books - detail),
                )
            )
    return len(pairs), out


@detector("unposted_documents")
def unposted_documents(s, _):
    out, n = [], 0
    for model, rows in (
        (Invoice, s.q(Invoice, posted=True)),
        (Bill, s.q(Bill, status="posted")),
        (Settlement, s.q(Settlement, status="confirmed")),
    ):
        booked = s.q(JournalEntry, source_model=model._meta.label_lower).values("source_id")
        n += rows.count()
        out += [hit(o, "No tiene asiento contable") for o in rows.exclude(pk__in=booked)[:50]]
    return n, out


@detector("impossible_balances")
def impossible_balances(s, _):
    banks, out = s.q(BankAccount, active=True, kind="bank").exclude(ledger_account=None), []
    for b in banks:
        t = JournalLine.objects.filter(org=s.org, account=b.ledger_account).aggregate(d=Sum("debit"), c=Sum("credit"))
        value = (t["d"] or ZERO) - (t["c"] or ZERO)
        if value < 0:
            out.append(hit(b, f"El saldo en libros es negativo: {cop(value)}", -value))
    if (cash := balance(s.org, "petty_cash")) < 0:
        out.append(note(f"La caja menor está en {cop(cash)}", "/libros", -cash))
    return banks.count() + 1, out


@detector("missing_support")
def missing_support(s, _):
    rows = s.q(Bill, status="posted", date__range=s.span).exclude(support_reason="Saldo de apertura")
    return simple(rows, without_support(rows.filter(document=None)), "No tiene el soporte original", "total")


@detector("advances_open")
def advances_open(s, _):
    rows = s.q(Advance, posted=True)
    late = rows.filter(applied__lt=F("amount")).filter(Q(legalize_by=None) | Q(legalize_by__lt=date.today()))
    return simple(rows, late, lambda a: f"Quedan {cop(a.balance)}. Define o revisa la fecha para legalizar.", "balance")


@detector("depreciation")
def depreciation(s, _):
    rows = s.q(Equipment, ownership="own", available_from__lte=s.end).exclude(status="retired")
    done = s.q(DepreciationRun, year=s.end.year, month=s.end.month).exists()
    pending = [e for e in rows if e.cost - e.residual > e.depreciated]
    return rows.count(), [] if done or not pending else [note("Falta registrar la depreciación del mes", "/libros")]


@detector("fx")
def fx(s, _):
    lines = JournalLine.objects.filter(org=s.org).exclude(currency="COP")
    parties = s.q(Party, foreign=True)
    rate = s.q(FxRate, date__range=s.span).exists()
    return lines.count() + parties.count(), [
        note("Registra la tasa de cambio de cierre con su fuente", "/r/fx-rates")
    ] if parties.exists() and not rate else []


@detector("indirect")
def indirect(s, _):
    rows = JournalLine.objects.filter(org=s.org, account__kind__in=["cost", "expense"], date__range=s.span)
    bare = (
        rows.filter(project=None, cost_center=None, order=None)
        .values("account__name")
        .annotate(d=Sum("debit"), c=Sum("credit"))
    )
    out = [
        note(
            f"«{r['account__name']}» tiene {cop(r['d'] - r['c'])} sin proyecto ni centro de costo",
            "/informes/pnl",
            abs(r["d"] - r["c"]),
        )
        for r in bare
        if r["d"] != r["c"]
    ]
    return rows.count(), out


@detector("results")
def results(s, _):
    rows = s.q(JournalEntry, date__range=s.span)
    drafts = s.q(Bill, date__range=s.span, status__in=["draft", "review", "returned"])
    return rows.count(), [hit(b, "El resultado del mes todavía no incluye este gasto", b.total) for b in drafts]


@detector("cash_position")
def cash_position(s, _):
    from modules.work.reports import forecast

    f = forecast(s.org)
    out = [
        note(f"En la semana del {w['start']:%d/%m} faltarían {cop(-w['closing'])}", "/informes/cash", -w["closing"])
        for w in f["weeks"]
        if w["closing"] < 0
    ]
    return len(f["weeks"]), out[:3]


@detector("period_open")
def period_open(s, _):
    rows = s.q(Period, year=s.end.year, month=s.end.month)
    return simple(rows, rows.filter(status="open"), "El mes sigue abierto")


@detector("electronic_cross")
def electronic_cross(s, _):
    docs = s.q(Document, kind="bill", issue_date__range=s.span).exclude(status="discarded")
    missing = docs.exclude(pk__in=s.q(Bill, status="posted").exclude(document=None).values("document"))
    return simple(docs, missing, "Llegó la factura y no está en los libros", "total")


@detector("rule_available")
def rule_available(s, key):
    states = ["verified", "example"] if s.org.practice else ["verified"]
    rows = s.q(RuleVersion, key=key)
    ok = (
        rows.filter(status__in=states, valid_from__lte=s.end).filter(Q(valid_to=None) | Q(valid_to__gte=s.end)).exists()
    )
    return 1, [] if ok else [note("No hay una regla validada para este periodo", "/r/rules")]


@detector("supplier_certificates")
def supplier_certificates(s, _):
    from modules.compliance.services import withholding_certificates

    rows = withholding_certificates(s.org, date(s.end.year, 1, 1), s.end)
    done = s.q(Obligation, kind="certificates", status="filed", end__year=s.end.year).exists()
    return len(rows), [] if done else [
        note(f"{r['name']}: {cop(r['amount'])} por certificar", "/impuestos", r["amount"]) for r in rows
    ]


@detector("territory")
def territory(s, _):
    rows = s.q(Invoice, posted=True, date__range=s.span).exclude(vat_basis="Saldo de apertura")
    return simple(rows, rows.filter(municipality=""), "Falta el municipio donde se prestó el servicio", "subtotal")


# --- Project closing -----------------------------------------------------------------------------------------------
@detector("project_final")
def project_final(s, arg):
    rows, out = s.q(Project, status="finished"), []
    for p in rows:
        f = financials(p)
        if arg == "balance" and f["contract"]["remaining"]:
            out.append(
                hit(
                    p, f"Quedan {cop(f['contract']['remaining'])} del contrato por explicar", f["contract"]["remaining"]
                )
            )
        if arg == "costs" and (
            f["open_accruals"] or p.lab_orders.exclude(status__in=["reported", "settled", "cancelled"]).exists()
        ):
            out.append(hit(p, "Hay costos esperando factura u órdenes de laboratorio abiertas"))
        if arg == "accounts":
            due = next(m["value"] for m in f["measures"] if m["key"] == "receivable")
            adv = sum((a.balance for a in Advance.objects.filter(project=p, posted=True)), ZERO)
            if due or adv:
                out.append(hit(p, f"Por cobrar {cop(due)} y anticipos sin aplicar {cop(adv)}", due + adv))
        if (
            arg == "deed"
            and not AttachmentLink.objects.filter(
                model="projects.project", object_id=p.pk, purpose="settlement"
            ).exists()
        ):
            out.append(hit(p, "Falta adjuntar el acta de liquidación"))
        if (
            arg == "experience"
            and not AttachmentLink.objects.filter(
                model="projects.project", object_id=p.pk, purpose="experience"
            ).exists()
        ):
            out.append(hit(p, "Pide la certificación de experiencia"))
        if arg == "result" and f["cost"]["result"] < 0:
            out.append(hit(p, f"Cerró con una pérdida de {cop(-f['cost']['result'])}", -f["cost"]["result"]))
    return rows.count(), out


@detector("rules_review")
def rules_review(s, _):
    rows, old = s.q(RuleVersion).exclude(status__in=["withdrawn", "example"]), date.today() - timedelta(days=30)
    bad = rows.filter(Q(checked_at=None) | Q(checked_at__lt=old) | Q(status="unverified"))
    if not rows.exists():
        return 1, [note("Todavía no hay reglas propias validadas", "/r/rules")]
    return simple(rows, bad, "Comprueba si la fuente cambió")


@detector("backup")
def backup(s, _):
    from modules.work.backup import last_backup

    copy = last_backup()
    fresh = copy and (date.today() - copy["at"].date()).days <= 30
    return 1, [] if fresh else [note("Falta una copia de seguridad reciente y comprobada", "/ajustes/copias")]


@detector("jobs")
def jobs(s, _):
    rows = Job.objects.filter(org=s.org)
    return rows.count(), [
        note(f"Una automatización no terminó: {j.error}", "/automatizaciones") for j in rows.filter(state="failed")[:50]
    ]


CLOSE_CHECKS = [  # key, detector, title, level, step
    ("integrity", "integrity", "Diferencias entre libros y detalles", "block", "adjustments"),
    ("bank", "bank_open:", "Movimientos bancarios sin explicar", "warn", "banks"),
    ("bank_balance", "bank_balance:", "Cuentas que no cuadran con su extracto", "warn", "banks"),
    ("documents", "documents:", "Documentos por revisar", "warn", "documents"),
    ("cutoff", "cutoff:", "Compras del mes sin registrar", "warn", "documents"),
    ("claims", "claims_math:", "Actas que superan el contrato", "block", "projects"),
    ("orders", "third_party_invoices:", "Trabajos de terceros sin factura", "warn", "projects"),
    ("payroll", "payroll_stage:posted", "Nómina sin terminar", "warn", "payroll_taxes"),
    ("territory", "territory:", "Ingresos sin municipio", "warn", "payroll_taxes"),
    ("depreciation", "depreciation:", "Depreciación pendiente", "warn", "adjustments"),
    ("advances", "advances_open:", "Anticipos por legalizar", "warn", "adjustments"),
    ("payments", "payments:unconfirmed", "Pagos sin resultado confirmado", "warn", "banks"),
    ("jobs", "jobs:", "Automatizaciones que no terminaron", "warn", "reports"),
]


def run(spec: str, scan: Scan):
    name, _, arg = spec.partition(":")
    return DETECTORS[name](scan, arg)


def preflight(period) -> list[dict]:
    start, end = month_range(period)
    scan = Scan(period.org, start, end)
    out = []
    for key, spec, title, level, step in CLOSE_CHECKS:
        examined, found = run(spec, scan)
        out.append(
            {
                "key": key,
                "title": title,
                "level": level,
                "step": step,
                "examined": examined,
                "count": len(found),
                "findings": found[:50],
                "total": f"{sum((Decimal(f['amount']) for f in found), ZERO):.2f}",
            }
        )
    return out


@detector("foreign_sales")
def foreign_sales(s, _):
    rows = s.q(Invoice, party__foreign=True)
    return simple(rows, without_support(rows, "export"), "Adjunta el soporte de dónde se utiliza el servicio", "total")
