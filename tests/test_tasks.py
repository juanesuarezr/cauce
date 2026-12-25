"""Every check behind the 215 tasks: it notices the problem in live data and stops when the problem is fixed.

Each case is a generator. Before the first yield it creates the problem; after it, it solves it.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from core.models import CostCenter, Delegation, Site
from django.db import models
from modules.compliance.models import CorporateAct, Obligation, RuleVersion
from modules.files.models import AttachmentLink, Document, StoredFile
from modules.finance.models import (
    Advance,
    BankAccount,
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
    Note,
    Party,
    PaymentIntent,
    PurchaseOrder,
    Settlement,
)
from modules.inventory.models import DepreciationRun, Equipment, Item, Maintenance, StockCount, StockLot, WasteRecord
from modules.lab.models import (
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
from modules.ledger.models import Account, Accrual, JournalEntry, JournalLine, Period
from modules.payroll.models import Employee, PayrollEvent, PayrollRun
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
    StaffAssignment,
    TimeEntry,
    VentureReport,
)
from modules.work.catalog import definitions
from modules.work.detectors import Scan, run
from modules.work.engine import window

TODAY = date.today()
OLD = TODAY - timedelta(days=200)
CASES = {}
COUNTER = iter(range(10_000, 99_999))


def case(*checks):
    def add(fn):
        CASES.update(dict.fromkeys(checks, fn))
        return fn

    return add


class World:
    """Makes rows straight in the tables, filling what the model requires and the case does not care about."""

    def __init__(self, org):
        self.org = org

    def one(self, model):
        return model.objects.filter(org=self.org).first() or self.make(model)

    def make(self, model, /, **given):
        values = {}
        for f in model._meta.concrete_fields:
            if f.name in given or f.primary_key or f.has_default() or f.null or getattr(f, "auto_now_add", False):
                continue
            if f.name == "org":
                values["org"] = self.org
            elif isinstance(f, models.ForeignKey):
                values[f.name] = self.one(f.related_model)
            elif isinstance(f, models.DateTimeField):
                continue
            elif isinstance(f, models.DateField):
                values[f.name] = TODAY
            elif isinstance(f, (models.DecimalField, models.IntegerField)):
                values[f.name] = 1
            elif isinstance(f, models.CharField) and not f.blank:
                values[f.name] = f.choices[0][0] if f.choices else str(next(COUNTER))[: f.max_length]
        if isinstance(model._meta.get_field("number") if hasattr(model, "number") else None, models.IntegerField):
            values.setdefault("number", next(COUNTER))
        return model.objects.create(**{**values, **given})

    def support(self, obj, purpose="support"):
        file = StoredFile.objects.filter(org=self.org).first() or self.make(StoredFile)
        return self.make(AttachmentLink, model=obj._meta.label_lower, object_id=obj.pk, purpose=purpose, file=file)

    def project(self, **kw):
        return self.make(Project, **{"status": "active", "municipality": "Valle Verde", **kw})

    def order(self, **kw):
        kw.setdefault("party", self.one(Party))
        return self.make(ServiceOrder, **{"kind": "external", "status": "open", "approval_evidence": "Correo", **kw})

    def invoice(self, **kw):
        values = {
            "prep_status": "issued",
            "posted": True,
            "total": 1000,
            "subtotal": 1000,
            "municipality": "Valle Verde",
        }
        return self.make(Invoice, **{**values, "due_date": TODAY + timedelta(days=30), **kw})

    def bill(self, **kw):
        return self.make(Bill, **{"status": "posted", "total": 1000, "due_date": TODAY + timedelta(days=30), **kw})


def put(obj, **values):
    """Update without the model's own rules: these tests build states, the scenarios test the way there."""
    type(obj)._base_manager.filter(pk=obj.pk).update(**values)


# --- Company


PROFILE = [
    "legal_representative,chamber_certificate",
    "regime,vat,withholding_agent,self_withholding,large_taxpayer,vat_period",
    "accounting_group,policies_approved",
    "statutory_auditor",
    "access_reviewed",
    "group_control",
    "beneficial_owners",
    "archive_policy",
]


@case(*(f"profile:{keys}" for keys in PROFILE))
def profile(w, arg):
    def answer(**changes):
        w.org.fiscal_profile = {**w.org.fiscal_profile, **changes}
        w.org.save()

    keys = arg.split(",")
    answer(**{k: {"value": "yes"} for k in keys})
    answer(**{keys[0]: {"value": "unknown"}})
    yield
    answer(**{keys[0]: {"value": "yes"}})


@case("local_registry")
def local_registry(w, _):
    w.project(municipality="Río Claro")
    yield
    w.make(Site, municipality="Río Claro", local_registry="RIT 1")


@case("cost_centers")
def cost_centers(w, _):
    p = w.project(cost_center=None)
    yield
    put(p, cost_center=w.one(CostCenter))


@case("opening")
def opening(w, _):
    account = Account.objects.get(org=w.org, semantic="opening")
    before = JournalLine.objects.filter(org=w.org, account=account).count()
    entry = w.make(JournalEntry)
    line = w.make(JournalLine, entry=entry, account=account, debit=7)
    yield
    JournalLine.objects.filter(pk=line.pk)._raw_delete("default")
    assert JournalLine.objects.filter(org=w.org, account=account).count() == before


@case("access")
def access(w, _):
    people = list(w.org.memberships.all()[:2])
    d = w.make(Delegation, giver=people[0], receiver=people[1], start=TODAY, end=TODAY + timedelta(days=2))
    yield
    put(d, revoked=True)


@case("due_dates")
def due_dates(w, _):
    o = w.make(Obligation, status="open", official_date=None)
    yield
    put(o, official_date=TODAY, internal_date=TODAY, responsible="Contabilidad")


@case(*{d.check for d in definitions().values() if d.check.startswith("obligation:")})
def obligation(w, kinds):
    Obligation.objects.filter(org=w.org).delete()
    o = w.make(Obligation, kind=kinds.split(",")[0], status="open", end=TODAY)
    yield
    put(o, status="filed")


@case(*{d.check for d in definitions().values() if d.check.startswith("decision:")})
def decision(w, kinds):
    act = w.make(CorporateAct, kind=kinds.split(",")[0], date=TODAY)
    yield
    w.support(act)


# --- Offers


@case("offers_terms")
def offers_terms(w, _):
    o = w.make(Opportunity, status="open", payment_form="")
    yield
    put(o, payment_form="Por hitos")


@case("offer_math")
def offer_math(w, _):
    o = w.make(OfferVersion, status="draft")
    yield
    w.make(OfferLine, offer=o, kind="travel", quantity=2, rate=100, source="Cotización")


@case(*{d.check for d in definitions().values() if d.check.startswith("offer_component:")})
def offer_component(w, kinds):
    o = w.make(OfferVersion, status="draft")
    yield
    for kind in kinds.split(","):
        w.make(OfferLine, offer=o, kind=kind, quantity=1, rate=1)


@case("offer_rates")
def offer_rates(w, _):
    x = w.make(OfferLine, offer=w.make(OfferVersion, status="draft"), source="")
    yield
    put(x, source="Tarifa 2026")


@case("offer_cash")
def offer_cash(w, _):
    o = w.make(OfferVersion, status="draft")
    yield
    w.make(OfferLine, offer=o, kind="financing")


@case("requirements:experience,rup", "requirements:annex,certificate")
def requirements(w, kinds):
    need = {"kind": kinds.split(",")[0], "name": "Requisito"}
    o = w.make(Opportunity, status="open", requirements=[need])
    yield
    put(o, requirements=[{**need, "done": True}])


@case("indexes")
def indexes(w, _):
    f = dict.fromkeys(
        ("current_assets", "current_liabilities", "assets", "liabilities", "equity", "operating_profit", "interest"),
        "10",
    )
    o = w.make(Opportunity, status="open", financials={**f, "current_liabilities": "0", "interest": "0"})
    yield
    put(o, financials=f)


# --- Contracts


@case("contract_card")
def contract_card(w, _):
    p = w.project(contract_number="", start=TODAY, end=TODAY + timedelta(days=300))
    yield
    put(p, contract_number="C-1")
    w.make(ContractVersion, project=p, status="approved")


@case("project_budget")
def project_budget(w, _):
    p = w.project(budget={})
    yield
    put(p, budget={"total_cost": "10"}, director=w.org.memberships.first().user)


@case("milestones")
def milestones(w, _):
    p = w.project()
    yield
    w.make(Milestone, project=p, due_date=TODAY + timedelta(days=90))


@case("guarantee_terms")
def guarantee_terms(w, _):
    p = w.project(guarantee_rate=Decimal("0.05"), guarantee_terms="")
    yield
    put(p, guarantee_terms="Al liquidar")


@case("policies")
def policies(w, _):
    p = w.make(Policy, project=w.project(), end=TODAY + timedelta(days=5))
    yield
    put(p, end=TODAY + timedelta(days=365))


@case("changes_unsigned")
def changes_unsigned(w, _):
    c = w.make(ContractVersion, project=w.project(), status="draft")
    yield
    put(c, status="approved")


@case("advance_basis")
def advance_basis(w, _):
    a = w.make(Advance, nature="advance")
    yield
    w.support(a)


@case("advances_unposted")
def advances_unposted(w, _):
    a = w.make(Advance, posted=False)
    yield
    put(a, posted=True)


@case("advance_funds")
def advance_funds(w, _):
    p = w.project()
    w.make(Advance, nature="advance", posted=True, project=p, amount=10)
    yield
    w.make(BankAccount, kind="restricted", project=p)


@case("advance_amortization")
def advance_amortization(w, _):
    c = w.make(ProgressClaim, project=w.project(advance_rate=Decimal("0.3")), status="draft", advance_amount=0)
    yield
    put(c, advance_amount=3)


# --- Execution


@case("time_unapproved")
def time_unapproved(w, _):
    t = w.make(TimeEntry, week=TODAY - timedelta(days=TODAY.weekday()), hours=Decimal(8), approved=False)
    yield
    put(t, approved=True)


@case("staff")
def staff(w, _):
    x = w.make(StaffAssignment, project=w.project(), authorized=False)
    yield
    put(x, authorized=True)


@case("claims_math")
def claims_math(w, _):
    p = w.project()
    w.make(ContractVersion, project=p, status="approved", value=100)
    c = w.make(ProgressClaim, project=p, status="review", subtotal=150)
    yield
    put(c, subtotal=100)


@case("deliverables")
def deliverables(w, _):
    m = w.make(Milestone, project=w.project(), due_date=OLD)
    yield
    put(m, done_at=TODAY, accepted_at=TODAY)


@case("acceptance")
def acceptance(w, _):
    c = w.make(ProgressClaim, project=w.project(), status="approved")
    yield
    put(c, status="accepted")


@case("reimbursables")
def reimbursables(w, _):
    x = w.make(Expense, reimbursable=True, status="review")
    yield
    put(x, status="approved")
    w.support(x)


@case("cost_to_complete")
def cost_to_complete(w, _):
    p = w.project(estimate_to_complete=None)
    yield
    put(p, estimate_to_complete=0)


@case("measures_gap")
def measures_gap(w, _):
    p = w.project()
    c = w.make(ProgressClaim, project=p, status="accepted", subtotal=500)
    yield
    put(c, status="rejected")


@case("recognition")
def recognition(w, _):
    p = w.project()
    c = w.make(ProgressClaim, project=p, status="approved", subtotal=500)
    yield
    put(c, status="rejected")


@case("onerous")
def onerous(w, _):
    p = w.project(estimate_to_complete=900)
    w.make(ContractVersion, project=p, status="approved", value=500)
    yield
    put(p, estimate_to_complete=100)


@case("client_file:all", "client_file:secop", "client_file:siif")
def client_file(w, channel):
    d = w.make(
        ContractDocument, project=w.project(), status="missing", channel="secop" if channel == "all" else channel
    )
    yield
    put(d, status="accepted")


@case("contributions_certificate")
def contributions_certificate(w, _):
    p = w.project(party=w.make(Party, is_public=True))
    yield
    w.make(ContractDocument, project=p, name="Certificación de aportes", status="ready")


@case("stamps")
def stamps(w, _):
    d = w.make(Deduction, kind="stamp")
    yield
    w.support(d)


@case("venture_members")
def venture_members(w, _):
    from modules.projects.models import VentureMember

    v = w.make(JointVenture, status="active")
    w.make(VentureMember, venture=v, percent=60)
    yield
    w.make(VentureMember, venture=v, percent=40)


@case("venture_protocol")
def venture_protocol(w, _):
    v = w.make(JointVenture, status="active", nit="")
    yield
    put(v, nit="901", invoicing_mode="venture", representative="Alguien")


@case("venture_reports:", "venture_reports:balances")
def venture_reports(w, _):
    r = w.make(VentureReport, date=TODAY, contributions=5, contributions_books=1)
    yield
    put(r, contributions_books=5, certified=True, posted=True)


@case("venture_settle")
def venture_settle(w, _):
    v = w.make(JointVenture, status="active", project=w.project(status="finished"))
    yield
    put(v, status="settled")


# --- Laboratory


@case("order_payer")
def order_payer(w, _):
    o = w.order(approval_evidence="")
    yield
    put(o, approval_evidence="Orden de compra")


@case("order_links")
def order_links(w, _):
    o = w.order(status="field")
    yield
    w.make(Sample, order=o)
    w.make(ServiceItem, order=o)


@case("quotes")
def quotes(w, _):
    q = w.make(LabQuote, status="draft")
    yield
    put(q, status="approved")


@case("order_prices")
def order_prices(w, _):
    x = w.make(ServiceItem, order=w.order(), price=0, package=None)
    yield
    put(x, price=10)


@case("quote_scope:", "quote_scope:drinking")
def quote_scope(w, _):
    x = w.make(LabQuoteLine, quote=w.make(LabQuote, status="draft", water_type="drinking"), capability="unknown")
    yield
    put(x, capability="yes")


@case("outsourcing")
def outsourcing(w, _):
    o = w.order()
    w.make(ServiceItem, order=o, outsourced=1)
    yield
    w.make(PurchaseOrder, order=o)


@case("campaign_budget")
def campaign_budget(w, _):
    c = w.make(Campaign, done=False, budget=None)
    yield
    put(c, budget=10)


@case("order_conditions")
def order_conditions(w, _):
    q = w.make(LabQuote, status="draft", conditions="")
    yield
    put(q, conditions="Urgencia: 30 % adicional")


@case("field_advances")
def field_advances(w, _):
    a = w.make(Advance, nature="employee", posted=True, amount=10)
    yield
    put(a, applied=10)


@case("samples_custody")
def samples_custody(w, _):
    x = w.make(Sample, order=w.order(), campaign=None)
    yield
    put(x, campaign=w.make(Campaign, custody="CC-1"))


@case("samples_exceptions")
def samples_exceptions(w, _):
    x = w.make(Sample, order=w.order(), status="rejected", decision="")
    yield
    put(x, decision="repeat")


@case("items_mismatch")
def items_mismatch(w, _):
    x = w.make(ServiceItem, order=w.order(status="lab"), authorized=2, processed=1, reported=1)
    yield
    put(x, processed=2, reported=2)


@case("quality_cost")
def quality_cost(w, _):
    x = w.make(Occurrence, kind="control", cost=None)
    yield
    put(x, cost=5)


@case("occurrence_decision")
def occurrence_decision(w, _):
    x = w.make(Occurrence, decision="pending")
    yield
    put(x, decision="absorbed")


@case("third_party_invoices")
def third_party_invoices(w, _):
    a = w.make(Accrual, order=w.order(), status="open")
    c = w.make(OrderCost, order=w.order(), category="third", amount=None)
    yield
    put(a, status="matched")
    put(c, amount=5)


@case("reports_undelivered")
def reports_undelivered(w, _):
    r = w.make(ReportVersion, delivered_at=None)
    yield
    put(r, delivered_at=TODAY)


@case("orders_unbilled", "lab_exceptions")
def orders_unbilled(w, _):
    o = w.order(status="reported")
    w.make(ServiceItem, order=o, price=10, authorized=1, processed=1, reported=1)
    w.make(ReportVersion, order=o, status="current", delivered_at=TODAY)
    yield
    put(o, status="settled")


@case("internal_transfer")
def internal_transfer(w, _):
    o = w.order(kind="internal", project=w.one(Project), status="reported")
    c = w.make(OrderCost, order=o, category="staff", amount=10)
    yield
    put(c, transferred=10) if hasattr(c, "transferred") else c.delete()


# --- Supplies and equipment


@case("lots")
def lots(w, _):
    x = w.make(StockLot, quantity=1, expires=None)
    yield
    put(x, expires=TODAY + timedelta(days=300), supplier=w.one(Party))


@case("units")
def units(w, _):
    i = w.make(Item, active=True, unit="ml", purchase_unit="caja", factor=1)
    yield
    put(i, factor=500)


@case("stock_review")
def stock_review(w, _):
    i = w.make(Item, active=True, minimum=5)
    c = w.make(StockCount, status="pending", date=TODAY)
    yield
    w.make(StockLot, item=i, quantity=9, expires=TODAY + timedelta(days=300))
    put(c, status="approved")


@case("expired")
def expired(w, _):
    x = w.make(StockLot, quantity=1, expires=OLD)
    yield
    put(x, quantity=0)


@case("equipment_card")
def equipment_card(w, _):
    e = w.make(Equipment, custodian="", location="Sede", available_from=TODAY, ownership="own", cost=5)
    yield
    put(e, custodian="Metrología")


@case("maintenance:", "maintenance:audit,proficiency")
def maintenance(w, kinds):
    kind = kinds.split(",")[0] or "calibration"
    m = w.make(Maintenance, kind=kind, equipment=w.one(Equipment), due_date=TODAY)
    yield
    put(m, done_at=TODAY, certificate="CERT-1")


@case("waste")
def waste(w, _):
    x = w.make(WasteRecord, manifest="")
    yield
    put(x, manifest="M-1", certificate="C-1", bill=w.one(Bill))


# --- Cost


@case("order_cost_gaps")
def order_cost_gaps(w, _):
    o = w.order(status="reported")
    yield
    for category in ("field", "staff", "supplies"):
        w.make(OrderCost, order=o, category=category, amount=1)


@case("shared_costs")
def shared_costs(w, _):
    c = w.make(Campaign, done=True)
    c.orders.add(w.order(), w.order())
    yield
    w.make(AllocationBatch, source_key=f"campaign:{c.pk}")


@case("equipment_cost")
def equipment_cost(w, _):
    e = w.make(Equipment, status="active", hourly_cost=0)
    yield
    put(e, hourly_cost=9)


@case("order_variance")
def order_variance(w, _):
    o = w.order(budget=5, date=TODAY)
    c = w.make(OrderCost, order=o, category="staff", amount=50)
    yield
    put(c, amount=1)


@case("lab_margin")
def lab_margin(w, _):
    o = w.order(date=TODAY, status="reported")
    w.make(OrderCost, order=o, category="staff", amount=None)
    yield
    put(o, status="cancelled")


@case("orders_loss")
def orders_loss(w, _):
    o = w.order(date=TODAY, status="reported")
    w.make(Invoice, order=o, posted=True, prep_status="issued", subtotal=10, total=10)
    for category in ("field", "staff", "supplies"):
        w.make(OrderCost, order=o, category=category, amount=50)
    yield
    o.costs.update(amount=1)


# --- Sales


INVOICE_DATA = {
    "invoice_data:party,origin": {"order": None, "project": None},
    "invoice_data:operation_date": {"operation_date": None},
    "invoice_data:vat_basis": {"vat_basis": ""},
    "invoice_data:operation_date,vat_basis": {"vat_basis": "", "operation_date": None},
}


@case(*INVOICE_DATA)
def invoice_data(w, arg):
    good = {"operation_date": TODAY, "vat_basis": "Servicio gravado", "project": w.one(Project)}
    i = w.invoice(prep_status="draft", posted=False, party=w.make(Party, email="a@example.invalid"), **good)
    put(i, **INVOICE_DATA[f"invoice_data:{arg}"])
    yield
    put(i, **good)


@case("invoice_lab_vat")
def invoice_lab_vat(w, _):
    i = w.invoice(prep_status="draft", posted=False, order=w.order(), vat_basis="")
    yield
    put(i, vat_basis="Concepto del cliente")


@case("invoice_withholding")
def invoice_withholding(w, _):
    i = w.invoice(prep_status="draft", posted=False, party=w.make(Party, withholding_agent="yes"))
    yield
    w.make(Deduction, invoice=i, kind="income_withholding")


INVOICE_STATE = {
    "to_issue": ({"prep_status": "ready"}, {"prep_status": "issued"}),
    "fiscal": ({"fiscal_status": "sent"}, {"fiscal_status": "validated"}),
    "delivery": ({"delivered_at": None}, {"delivered_at": TODAY}),
    "filing": ({"filing_status": "none"}, {"filing_status": "filed"}),
    "returned": ({"filing_status": "returned"}, {"filing_status": "filed"}),
    "contingency": ({"fiscal_status": "contingency"}, {"fiscal_status": "validated"}),
    "unposted": ({"posted": False}, {"posted": True}),
}


@case(*(f"invoices_state:{k}" for k in INVOICE_STATE))
def invoices_state(w, arg):
    bad, good = INVOICE_STATE[arg]
    i = w.invoice(**bad)
    yield
    put(i, **good)


@case("notes")
def notes(w, _):
    n = w.make(Note, invoice=w.invoice(), posted=False)
    yield
    put(n, posted=True)


# --- Receivables


@case("overdue", "impairment")
def overdue(w, _):
    i = w.invoice(due_date=OLD)
    yield
    put(i, settled=1000)


@case("collection")
def collection(w, _):
    i = w.invoice(due_date=OLD, next_action="")
    yield
    put(i, next_action="Llamar el lunes")


@case("expected_cash")
def expected_cash(w, _):
    w.make(Settlement, direction="in")
    i = w.invoice(settled=400)
    yield
    put(i, settled=1000)


@case("deduction_support")
def deduction_support(w, _):
    d = w.make(Deduction, kind="municipal_withholding", municipality="")
    yield
    put(d, municipality="Valle Verde")


@case("bank_open:in", "bank_open:unidentified", "bank_open:card")
def bank_open(w, arg):
    bank = w.make(BankAccount, kind="card" if arg == "card" else "bank")
    x = w.make(BankLine, bank_account=bank, amount=10, date=OLD, status="open")
    yield
    put(x, status="matched")


@case("customer_certificates")
def customer_certificates(w, _):
    d = w.make(Deduction, kind="income_withholding", applied=True, certificate=False)
    yield
    put(d, certificate=True)


@case("guarantees_due")
def guarantees_due(w, _):
    d = w.make(Deduction, kind="contract_guarantee", applied=True, amount=10, release_date=TODAY)
    yield
    put(d, released=10)


@case("assignments")
def assignments(w, _):
    i = w.invoice()
    w.make(FiscalEvent, invoice=i, kind="assignment")
    yield
    put(i, settled=1000)


# --- Purchases


@case("suppliers")
def suppliers(w, _):
    p = w.make(Party, is_supplier=True, must_invoice="unknown")
    yield
    put(p, must_invoice="yes", activity="7120")


@case("documents")
def documents(w, _):
    d = w.make(Document, status="compare")
    yield
    put(d, status="done")


def bill_case(check, bad, good=None, purpose=None, supplier=None):
    @case(f"bills:{check}")
    def run_case(w, _):
        b = w.bill(supplier=w.make(Party, is_supplier=True, **(supplier or {})), **bad)
        yield
        if purpose:
            w.support(b, purpose)
        put(b, **(good or {}))


bill_case("conformity", {"status": "review", "no_order_reason": "Compra menor"}, purpose="conformity")
bill_case("disputes", {"dispute": "Cobran de más"}, {"dispute": ""})
bill_case(
    "must_invoice", {"support_type": "account"}, {"support_type": "invoice"}, supplier={"must_invoice": "unknown"}
)
bill_case("support_document", {"support_type": "support_document"}, purpose="support")
bill_case("contractors", {"status": "review"}, purpose="contributions", supplier={"must_invoice": "no"})
bill_case("withholding", {"status": "review", "withholding": 0}, {"withholding_support": "No aplica por la base"})
bill_case("unposted", {"status": "review"}, {"status": "posted"})
bill_case("vat", {"status": "review", "vat": 19, "vat_deductible": False}, {"vat_deductible": True})
bill_case("foreign", {"support_type": "foreign"}, purpose="support", supplier={"foreign": True})


@case("bills:acks")
def acks(w, _):
    b = w.bill(support_type="invoice", date=TODAY)
    yield
    for kind in ("receipt_ack", "goods_ack"):
        w.make(FiscalEvent, bill=b, kind=kind)


@case("supplier_advances")
def supplier_advances(w, _):
    a = w.make(Advance, nature="supplier", posted=True, amount=10)
    yield
    put(a, applied=10)


# --- Payments


@case("payables_due")
def payables_due(w, _):
    b = w.bill(due_date=TODAY)
    yield
    put(b, settled=1000)


@case("payments:alerts")
def payment_alerts(w, _):
    p = w.make(PaymentIntent, status="prepared", amount=10)
    yield
    put(p, status="rejected")


@case("payments:approval", "payments:unconfirmed")
def payments(w, arg):
    p = w.make(PaymentIntent, status="prepared" if arg == "approval" else "unknown", amount=10)
    yield
    put(p, status="confirmed")


@case("bank_balance")
def bank_balance(w, _):
    account = w.make(Account)
    b = w.make(BankAccount, active=True, ledger_account=account)
    yield
    put(b, active=False)


@case("cash_count")
def cash_count(w, _):
    CashCount.objects.filter(org=w.org).delete()
    x = w.make(Expense, status="review")
    yield
    put(x, status="approved")
    w.make(CashCount, date=TODAY)


@case("loans")
def loans(w, _):
    loan = w.make(Loan)
    yield
    w.make(LoanInstallment, loan=loan, due_date=TODAY + timedelta(days=30))


@case("suppliers_statement")
def suppliers_statement(w, _):
    p = w.make(Party, is_supplier=True)
    w.bill(supplier=p, date=TODAY)
    twin = w.bill(supplier=p, date=TODAY)
    yield
    put(twin, status="reversed")


# --- People


@case("employees")
def employees(w, _):
    e = w.make(Employee, party=w.make(Party), end=None, health_provider="")
    yield
    put(e, health_provider="EPS", pension_fund="AFP", severance_fund="Fondo", cost_center=w.one(CostCenter))


@case("payroll_events:")
def payroll_events(w, _):
    x = w.make(PayrollEvent, date=TODAY, approved=False)
    yield
    put(x, approved=True)


STAGES = {
    "simulated": {"status": "simulated"},
    "approved": {"status": "approved"},
    "posted": {"status": "posted"},
    "pila": {"pila_receipt": "P-1"},
    "electronic": {"electronic_receipt": "E-1"},
}


@case(*(f"payroll_stage:{k}" for k in STAGES), "benefits")
def payroll_stage(w, arg):
    w.one(Employee)
    PayrollRun.objects.filter(org=w.org, year=TODAY.year, month=TODAY.month).delete()
    r = w.make(PayrollRun, kind="monthly", year=TODAY.year, month=TODAY.month, status="draft")
    yield
    put(r, **STAGES.get(arg, {"status": "posted"}))


@case("absences")
def absences(w, _):
    x = w.make(PayrollEvent, kind="sick", approved=True, recovered=False)
    yield
    put(x, recovered=True)


@case("exits")
def exits(w, _):
    e = w.make(Employee, party=w.make(Party), end=TODAY)
    yield
    w.support(e, "settlement")


# --- Close


@case("cutoff")
def cutoff(w, _):
    o = w.make(PurchaseOrder, status="received", amount=10)
    yield
    w.bill(purchase_order=o)


@case("integrity")
def integrity(w, _):
    w.org.refresh_from_db()
    x = w.make(StockLot, quantity=1, value=33)
    yield
    put(x, value=0)


@case("missing_support")
def missing_support(w, _):
    b = w.bill(date=TODAY, document=None)
    yield
    w.support(b)


@case("advances_open")
def advances_open(w, _):
    a = w.make(Advance, posted=True, amount=10, legalize_by=OLD)
    yield
    put(a, applied=10)


@case("depreciation")
def depreciation(w, _):
    DepreciationRun.objects.filter(org=w.org).delete()
    w.make(Equipment, ownership="own", cost=100, residual=0, available_from=OLD, status="active")
    yield
    w.make(DepreciationRun, year=TODAY.year, month=TODAY.month)


@case("fx")
def fx(w, _):
    w.make(Party, foreign=True)
    yield
    w.make(FxRate, date=TODAY)


@case("indirect")
def indirect(w, _):
    account = Account.objects.filter(org=w.org, kind="expense").first()
    x = w.make(JournalLine, entry=w.make(JournalEntry), account=account, debit=10, date=TODAY)
    yield
    put(x, cost_center=w.one(CostCenter))


@case("results")
def results(w, _):
    b = w.bill(date=TODAY, status="review")
    yield
    put(b, status="posted")


@case("cash_position")
def cash_position(w, _):
    b = w.bill(total=10**10, due_date=TODAY)
    yield
    put(b, settled=10**10)


@case("period_open")
def period_open(w, _):
    p, _new = Period.objects.get_or_create(org=w.org, year=TODAY.year, month=TODAY.month)
    put(p, status="open")
    yield
    put(p, status="closed")


@case("electronic_cross")
def electronic_cross(w, _):
    d = w.make(Document, kind="bill", issue_date=TODAY, status="review")
    yield
    w.bill(document=d)


@case(*{d.check for d in definitions().values() if d.check.startswith("rule_available:")})
def rule_available(w, key):
    rows = RuleVersion.objects.filter(org=w.org, key=key)
    ids = list(rows.values_list("pk", flat=True))
    rows.update(status="withdrawn")
    yield
    if not ids:
        ids = [w.make(RuleVersion, key=key, valid_from=OLD).pk]
    RuleVersion.objects.filter(pk__in=ids).update(status="verified", valid_from=OLD, valid_to=None)


@case("supplier_certificates")
def supplier_certificates(w, _):
    account = Account.objects.get(org=w.org, semantic="withholdings_payable")
    entry = w.make(JournalEntry)
    w.make(JournalLine, entry=entry, account=account, credit=10, date=TODAY, party=w.one(Party))
    yield
    w.make(Obligation, kind="certificates", status="filed", end=TODAY)


@case("territory")
def territory(w, _):
    i = w.invoice(municipality="", date=TODAY)
    yield
    put(i, municipality="Valle Verde")


# --- End of the project


@case("project_final:balance")
def final_balance(w, _):
    p = w.project(status="finished")
    c = w.make(ContractVersion, project=p, status="approved", value=100)
    yield
    put(c, value=0)


@case("project_final:costs")
def final_costs(w, _):
    o = w.order(project=w.project(status="finished"))
    yield
    put(o, status="settled")


@case("project_final:accounts")
def final_accounts(w, _):
    i = w.invoice(project=w.project(status="finished"))
    yield
    put(i, settled=1000)


@case("project_final:deed", "project_final:experience")
def final_support(w, arg):
    p = w.project(status="finished")
    yield
    w.support(p, "settlement" if arg == "deed" else "experience")


@case("project_final:result")
def final_result(w, _):
    p = w.project(status="finished")
    account = Account.objects.filter(org=w.org, kind="cost").first()
    x = w.make(JournalLine, entry=w.make(JournalEntry), account=account, debit=10, date=TODAY, project=p)
    yield
    put(x, project=None)


@case("rules_review")
def rules_review(w, _):
    r = w.make(RuleVersion, status="verified", checked_at=OLD)
    yield
    put(r, checked_at=TODAY)


@case("foreign_sales")
def foreign_sales(w, _):
    i = w.invoice(party=w.make(Party, foreign=True))
    yield
    w.support(i, "export")


CHECKS = sorted({d.check for d in definitions().values()})


def test_every_check_has_a_case():
    assert sorted(CASES) == CHECKS


@pytest.mark.parametrize("check", CHECKS)
def test_task_notices_and_clears(practice, check):
    definition = next(d for d in definitions().values() if d.check == check)
    _, start, end, _ = window(definition.cadence, TODAY)
    steps = CASES[check](World(practice), check.partition(":")[2])
    next(steps)
    scan = Scan(practice, start, end)
    examined, found = run(check, scan)
    assert examined and found, "The problem was not noticed"
    next(steps, None)
    _, left = run(check, scan)
    assert len(left) < len(found), "The task stays open after solving the problem"
