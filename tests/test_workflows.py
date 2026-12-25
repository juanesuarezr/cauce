"""The rest of the daily work, done the way the interface does it: by the person with that role, over HTTP."""

from datetime import date, timedelta
from decimal import Decimal as D

from test_scenarios import make_bill, one, prepared_payment

TODAY = date.today()
SOON = TODAY + timedelta(days=30)


def balance(practice, semantic):
    from modules.ledger.services import balance as books

    return books(practice, semantic)


def lines(who, practice, *rows):
    """Bank movements that arrived with a statement."""
    from modules.finance.models import BankAccount, BankLine, Statement

    account = BankAccount.objects.get(org=practice, name="Cuenta principal")
    n = BankLine.objects.filter(org=practice).count()
    statement = Statement.objects.create(org=practice, bank_account=account, start=TODAY, end=TODAY)
    return [
        BankLine.objects.create(
            org=practice,
            statement=statement,
            bank_account=account,
            date=TODAY,
            description=text,
            amount=D(amount),
            fingerprint=f"w{n}{i}",
        )
        for i, (text, amount) in enumerate(rows)
    ]


def test_payroll_month(who, practice):
    """Simulate, approve by someone else, post, pay, deliver, register receipts and correct."""
    elena, andres, marta, luisa = who("elena"), who("andres"), who("marta"), who("luisa")
    person = elena.new("parties", name="Persona Nueva", nit="1010999", kind="person", is_employee=True)
    center = elena.list("cost-centers")[0]["id"]
    worker = elena.new(
        "employees",
        party=person["id"],
        position="Auxiliar",
        start=str(TODAY - timedelta(days=400)),
        salary="2000000",
        cost_center=center,
        health_provider="EPS",
        pension_fund="Fondo",
        severance_fund="Fondo",
    )
    event = elena.new(
        "payroll-events", employee=worker["id"], kind="bonus", date=str(TODAY), amount="100000", support="Acta 1"
    )
    for e in elena.list("payroll-events"):
        if not e["approved"]:
            elena.do(f"payroll-events/{e['id']}/approve")
    assert elena.get(f"payroll-events/{event['id']}")["approved"]
    run = elena.list("payroll-runs")[0]
    run = elena.do(f"payroll-runs/{run['id']}/simulate")
    elena.do(f"payroll-runs/{run['id']}/approve", status=403)
    andres.do(f"payroll-runs/{run['id']}/approve")
    assert marta.do(f"payroll-runs/{run['id']}/post")["status"] == "posted"
    slips = elena.list("payslips", run=run["id"])
    assert len(slips) >= 2 and sum(D(s["net"]) for s in slips) == balance(practice, "salaries_payable")
    slip = slips[0]
    account = one(luisa.list("bank-accounts"), name="Cuenta principal")["id"]
    marta.do(f"payslips/{slip['id']}/pay", {"bank_account": account}, status=422)  # no verified account yet
    party = elena.get(f"employees/{slip['employee']}")["party"]
    own = luisa.new(
        "party-accounts", party=party, bank="Banco", kind="savings", account_number="5", holder_id="1010999"
    )
    andres.do(f"party-accounts/{own['id']}/verify", {"reason": "Certificación bancaria"})
    elena.do(f"payslips/{slip['id']}/delivered")
    assert elena.get(f"payslips/{slip['id']}")["delivered"]
    marta.do(f"payslips/{slip['id']}/pay", {"bank_account": account})
    elena.attach("payroll-runs", run["id"], "pila")
    elena.attach("payroll-runs", run["id"], "electronic")
    elena.do(f"payroll-runs/{run['id']}/receipt", {"kind": "pila", "reference": "PLANILLA-1"})
    elena.do(f"payroll-runs/{run['id']}/receipt", {"kind": "electronic", "reference": "CUNE-1"})
    marta.do(
        f"payroll-runs/{run['id']}/adjust",
        {"employee": slip["employee"], "amount": "50000", "date": str(TODAY), "reason": "Hora extra omitida"},
    )
    assert elena.get(f"payroll-runs/{run['id']}")["pila_receipt"] == "PLANILLA-1"


def test_obligation_from_draft_to_receipt(who):
    marta, andres = who("marta"), who("andres")
    o = marta.new(
        "obligations",
        kind="vat",
        name="IVA de práctica",
        period="2026-T1",
        start=str(TODAY - timedelta(days=60)),
        end=str(TODAY),
        official_date=str(SOON),
        official_source="Calendario de práctica",
        internal_date=str(SOON),
        responsible="Contabilidad",
    )
    marta.do(f"obligations/{o['id']}/filed", {"receipt": "", "date": str(TODAY)}, status=400)
    marta.do(f"obligations/{o['id']}/prepare")
    for filing in marta.list("filings", obligation=o["id"]):
        andres.raw("post", f"filings/{filing['id']}/review", {"reason": "Cifras conciliadas"})
    marta.attach("obligations", o["id"])
    done = marta.do(f"obligations/{o['id']}/filed", {"receipt": "ACUSE-1", "date": str(TODAY), "paid": "0"})
    assert done["status"] == "filed" and done["receipt"] == "ACUSE-1"
    other = marta.new("obligations", kind="property", name="Predial", period="2026")
    marta.do(f"obligations/{other['id']}/not-applicable", {"reason": "La sede es arrendada"})
    assert marta.get(f"obligations/{other['id']}")["status"] == "not_applicable"


def test_offer_becomes_a_project_and_ends(who):
    diana, andres = who("diana"), who("andres")
    customer = one(diana.list("projects"), code="RC-01")["party"]
    chance = diana.new(
        "opportunities", party=customer, name="Estudio de drenaje", payment_form="Por hitos", deadline=str(SOON)
    )
    offer = diana.new("offers", opportunity=chance["id"])
    diana.new(
        "offer-lines",
        offer=offer["id"],
        kind="travel",
        description="Visitas",
        quantity="4",
        rate="500000",
        source="Tarifa",
    )
    copy = diana.do(f"offers/{offer['id']}/copy")
    assert copy["id"] != offer["id"]
    assert andres.do(f"offers/{offer['id']}/approve")["status"] == "approved"
    project = diana.do(f"offers/{offer['id']}/convert", {"code": "ED-01", "municipality": "Valle Verde"})
    pk = project.get("project") or project["id"]
    assert diana.get(f"projects/{pk}")["code"] == "ED-01"
    diana.new("milestones", project=pk, name="Informe", due_date=str(SOON))
    diana.new(
        "policies",
        project=pk,
        insurer="Aseguradora",
        number="P-1",
        coverage="Cumplimiento",
        start=str(TODAY),
        end=str(SOON),
    )
    diana.new("contract-documents", project=pk, name="Acta de inicio", channel="email")
    for state in ("active", "finished"):
        diana.do(f"projects/{pk}/status", {"status": state, "reason": "Según el acta firmada"})
    assert diana.get(f"projects/{pk}")["status"] == "finished"


def test_claim_is_rejected_corrected_accepted_and_billed(who):
    diana, andres, marta = who("diana"), who("andres"), who("marta")
    project = one(diana.list("projects"), code="RC-01")["id"]
    item = diana.new("contract-items", project=project, description="Informe parcial", quantity="1", rate="1000000")
    claim = diana.new("claims", project=project, start=str(TODAY - timedelta(days=30)), end=str(TODAY), date=str(TODAY))
    row = {"lines": [{"item": item["id"], "quantity": "1"}]}
    diana.do(f"claims/{claim['id']}/lines", row)
    diana.do(f"claims/{claim['id']}/submit")
    andres.do(f"claims/{claim['id']}/reject", {"reason": "Falta la firma"})
    diana.do(f"claims/{claim['id']}/submit")
    andres.do(f"claims/{claim['id']}/approve")
    diana.do(f"claims/{claim['id']}/accept", {"date": str(TODAY), "note": "Correo del cliente"})
    invoice = marta.do(f"claims/{claim['id']}/invoice")
    pk = invoice.get("invoice") or invoice["id"]
    assert D(marta.get(f"invoices/{pk}")["subtotal"]) == D("1000000")
    marta.do(f"claims/{claim['id']}/invoice", status=409)


def test_hours_are_approved_by_someone_else(who, practice):
    diana, andres = who("diana"), who("andres")
    person = practice_person(practice)
    monday = TODAY - timedelta(days=TODAY.weekday())
    project = one(diana.list("projects"), code="RC-01")["id"]
    t = diana.new("time-entries", person=person, project=project, week=str(monday), hours="8")
    andres.do(f"time-entries/{t['id']}/approve")
    assert diana.get(f"time-entries/{t['id']}")["approved"]


def practice_person(practice):
    from modules.payroll.models import Employee

    return str(Employee.objects.filter(org=practice).first().party_id)


def test_joint_venture_share_reaches_the_books(who, practice):
    diana, marta = who("diana"), who("marta")
    v = diana.new(
        "ventures",
        name="Consorcio Ribera",
        kind="consorcio",
        nit="901",
        representative="Alguien",
        invoicing_mode="venture",
    )
    partner = one(diana.list("projects"), code="RC-01")["party"]
    diana.new("venture-members", venture=v["id"], is_us=True, percent="60")
    diana.new("venture-members", venture=v["id"], party=partner, percent="40")
    r = marta.new("venture-reports", venture=v["id"], date=str(TODAY), income="1000000", costs="600000", certified=True)
    marta.do(f"venture-reports/{r['id']}/post")
    marta.do(f"venture-reports/{r['id']}/post", status=409)
    from modules.ledger.models import JournalEntry

    entry = JournalEntry.objects.get(org=practice, source_id=r["id"])
    assert sum(x.debit for x in entry.lines.all()) == sum(x.credit for x in entry.lines.all()) > 0


def test_purchase_returned_claimed_and_acknowledged(who):
    diana, marta = who("diana"), who("marta")
    bill = make_bill(who)
    marta.do(f"bills/{bill['id']}/return", {"reason": "Falta el centro de costo"})
    diana.do(f"bills/{bill['id']}/submit")
    marta.do(f"bills/{bill['id']}/post")
    for kind in ("receipt_ack", "goods_ack"):
        diana.do(f"bills/{bill['id']}/event", {"kind": kind, "date": str(TODAY), "reference": "EV-1"})
    supplier = bill["supplier"]
    supplier = diana.new("parties", name="Taller Sin Factura", nit="80111", kind="person", is_supplier=True,
                         must_invoice="no", activity="4520")["id"]  # fmt: skip
    project = one(diana.list("projects"), code="RC-01")["id"]
    order = diana.new("purchase-orders", number="OC-9", supplier=supplier, description="Reactivos", amount="100000")
    direct = diana.new(
        "bills",
        supplier=supplier,
        number="M-9",
        subtotal="900000",
        total="900000",
        project=project,
        purchase_order=order["id"],
        support_type="support_document",
        support_reason="Cuenta de cobro",
    )
    marta.do(f"bills/{direct['id']}/withholding", {"rule": "tax.withholding_services"})
    diana.attach("bills", direct["id"], "conformity")
    diana.attach("bills", direct["id"])
    diana.do(f"bills/{direct['id']}/submit")
    held = D(marta.do(f"bills/{direct['id']}/post")["withholding"])
    given = one(marta.get("certificates/suppliers")["results"], party=supplier)
    assert held > 0 and D(given["amount"]) == held
    assert marta.raw("get", f"certificates/suppliers/{supplier}/pdf").content.startswith(b"%PDF")
    note = marta.new("notes", bill=bill["id"], number="NC-1", subtotal="1000", reason="Descuento acordado")
    before = D(marta.get(f"bills/{bill['id']}")["balance"])
    marta.do(f"notes/{note['id']}/post")
    assert D(marta.get(f"bills/{bill['id']}")["balance"]) == before - 1000


def test_expense_and_petty_cash(who, practice):
    diana, andres, luisa = who("diana"), who("andres"), who("luisa")
    bank = one(luisa.list("bank-accounts"), name="Cuenta principal")["id"]
    before = balance(practice, "petty_cash")
    luisa.do("petty-cash/fund", {"bank_account": bank, "amount": "300000", "date": str(TODAY)})
    assert balance(practice, "petty_cash") == before + 300000
    center = diana.list("cost-centers")[0]["id"]
    person = practice_person(practice)

    def make(n):
        return diana.new(
            "expenses", kind="petty", person=person, description=n, amount="20000", date=str(TODAY), cost_center=center
        )

    good, bad = make("Peajes"), make("Sin relación con el trabajo")
    for e in (good, bad):
        diana.attach("expenses", e["id"])
        diana.do(f"expenses/{e['id']}/submit")
    andres.do(f"expenses/{bad['id']}/reject", {"reason": "No corresponde a la empresa"})
    assert andres.do(f"expenses/{good['id']}/approve")["status"] == "approved"
    assert balance(practice, "petty_cash") == before + 280000
    luisa.new("cash-counts", date=str(TODAY), counted=str(before + 280000))


def test_payment_by_hand_is_confirmed_returned_and_undone(who):
    luisa, andres = who("luisa"), who("andres")
    p, bill = prepared_payment(who)
    andres.do(f"payment-intents/{p['id']}/approve")
    luisa.do(f"payments/{p['id']}/mark-sent", {"channel": "Portal del banco"})
    luisa.do(f"payments/{p['id']}/confirm", {"date": str(TODAY), "receipt": "TR-1"})
    assert D(luisa.get(f"bills/{bill['id']}")["balance"]) == 0
    luisa.do(f"payments/{p['id']}/returned", {"date": str(TODAY), "reason": "Cuenta inactiva"})
    assert D(luisa.get(f"bills/{bill['id']}")["balance"]) == D(bill["balance"])
    batch = luisa.do(
        "payments/prepare-batch",
        {"bills": [{"bill": bill["id"], "amount": bill["balance"]}], "bank_account": p["bank_account"]},
    )
    made = luisa.list("payments", status="prepared")
    assert batch and made
    luisa.do(f"payments/{made[0]['id']}/cancel", {"reason": "Se pagará la otra semana"})
    assert luisa.get(f"payments/{made[0]['id']}")["status"] == "cancelled"


def test_new_supplier_account_is_verified_by_another_person(who):
    luisa, andres = who("luisa"), who("andres")
    supplier = one(luisa.list("bills"), number="TA-0990")["supplier"]
    a = luisa.new(
        "party-accounts", party=supplier, bank="Otro", kind="savings", account_number="77", holder_id="901555210"
    )
    luisa.do(f"party-accounts/{a['id']}/verify", {"reason": "Llamada al número conocido"}, status=403)
    andres.do(f"party-accounts/{a['id']}/verify", {"reason": "Llamada al número conocido"})
    assert luisa.get(f"party-accounts/{a['id']}")["status"] == "verified"


def test_bank_lines_are_explained_linked_and_undone(who, practice):
    luisa, marta = who("luisa"), who("marta")
    fee, income, loan_in, quota = lines(
        who, practice, ("Comisión", "-15000"), ("Rendimientos", "900"), ("Desembolso", "5000000"), ("Cuota", "-550000")
    )
    luisa.do(f"bank-lines/{fee.pk}/classify", {"kind": "fee"})
    luisa.do(f"bank-lines/{income.pk}/classify", {"kind": "fee"}, status=422)
    luisa.do(f"bank-lines/{income.pk}/classify", {"kind": "interest_income"})
    before = balance(practice, "bank_fees")
    luisa.do(f"bank-lines/{fee.pk}/undo", {"reason": "Era otro concepto"})
    assert balance(practice, "bank_fees") == before - 15000
    lender = marta.new("parties", name="Banco Prestamista", nit="890", kind="company")
    loan = marta.new("loans", lender=lender["id"], reference="CR-1", principal="5000000", date=str(TODAY))
    q = marta.new("installments", loan=loan["id"], due_date=str(TODAY), principal="500000", interest="50000")
    luisa.do(f"bank-lines/{loan_in.pk}/link", {"loan": loan["id"]})
    luisa.do(f"bank-lines/{quota.pk}/link", {"installment": q["id"]})
    assert luisa.get(f"installments/{q['id']}")["paid"]
    assert balance(practice, "loans") == D("4500000")


def test_guarantee_and_certificate_after_collection(who, practice):
    luisa, marta = who("luisa"), who("marta")
    held = next(d for d in marta.list("deductions") if d["kind"] == "contract_guarantee")
    taxed = next(d for d in marta.list("deductions") if d["kind"].endswith("withholding"))
    marta.do(f"deductions/{taxed['id']}/certificate", status=422)
    marta.attach("deductions", taxed["id"], "certificate")
    marta.do(f"deductions/{taxed['id']}/certificate")
    assert marta.get(f"deductions/{taxed['id']}")["certificate"]
    from modules.finance.models import Deduction

    Deduction.objects.filter(pk=held["id"]).update(applied=True)  # as if the customer had already paid the rest
    before, refund = balance(practice, "guarantees"), lines(who, practice, ("Devolución de garantía", "1000"))[0]
    luisa.do(f"deductions/{held['id']}/release", {"bank_line": str(refund.pk), "amount": "1000"})
    assert balance(practice, "guarantees") == before - 1000


def test_invoice_follow_up_impairment_and_discard(who, practice):
    diana, marta = who("diana"), who("marta")
    issued = next(
        i
        for i in (marta.get(f"invoices/{x['id']}") for x in marta.list("invoices"))
        if i["posted"] and D(i["detail"]["balance"]) > 0
    )
    for kind in ("delivered", "filed", "returned", "contact"):
        diana.do(
            f"invoices/{issued['id']}/event", {"kind": kind, "date": str(TODAY), "reference": "R-1", "note": "Llamada"}
        )
    assert marta.get(f"invoices/{issued['id']}")["filing_status"] == "returned"
    marta.do(f"invoices/{issued['id']}/impair", {"amount": "1000", "date": str(TODAY), "reason": "Mora de 200 días"})
    assert D(marta.get(f"invoices/{issued['id']}")["detail"]["balance"]) == D(issued["detail"]["balance"]) - 1000
    draft = diana.new("invoices", party=issued["party"], date=str(TODAY))
    diana.do(f"invoices/{draft['id']}/discard", {"reason": "Se repitió"})
    assert diana.get(f"invoices/{draft['id']}")["prep_status"] == "void"


def test_equipment_stock_and_waste(who, practice):
    nora, marta, ivan = who("nora"), who("marta"), who("ivan")
    e = marta.new(
        "equipment", serial="S-9", name="pH-metro", cost="1200000", residual="0", life_months=12,
        available_from=str(TODAY - timedelta(days=60)), custodian="Nora", location="Sede",
    )  # fmt: skip
    before = balance(practice, "accumulated_depreciation")
    marta.do("depreciations/run", {"year": TODAY.year, "month": TODAY.month})
    assert balance(practice, "accumulated_depreciation") <= before - 100000
    marta.do("depreciations/run", {"year": TODAY.year, "month": TODAY.month}, status=409)
    nora.new("equipment-uses", equipment=e["id"], date=str(TODAY), hours="3")
    ivan.new("maintenance", equipment=e["id"], kind="calibration", due_date=str(SOON))
    nora.new("waste", description="Ácidos", quantity_kg="2")
    lot = next(x for x in nora.list("lots") if D(x["quantity"]) >= 5)
    half = str(D(lot["quantity"]) / 5)
    nora.do(f"lots/{lot['id']}/reserve", {"quantity": half})
    nora.do(f"lots/{lot['id']}/move", {"quantity": half, "warehouse": "Bodega 2"})
    nora.do(f"lots/{lot['id']}/write-off", {"quantity": half, "reason": "Se derramó"})
    nora.do(f"lots/{lot['id']}/status", {"status": "review", "reason": "Etiqueta dañada"})
    left = D(nora.get(f"lots/{lot['id']}")["quantity"])
    count = nora.new("stock-counts", lot=lot["id"], date=str(TODAY), counted=str(left - 1), explanation="Conteo físico")
    nora.do(f"stock-counts/{count['id']}/approve", {"reason": "Yo lo conté"}, status=409)
    marta.do(f"stock-counts/{count['id']}/approve", {"reason": "Revisado con la foto"})
    assert D(nora.get(f"lots/{lot['id']}")["quantity"]) == left - 1


def test_books_by_hand_and_owner_decisions(who, practice):
    marta, andres = who("marta"), who("andres")
    accounts = {a["semantic"]: a["id"] for a in marta.list("accounts") if a["semantic"]}
    row = {"date": str(TODAY), "memo": "Ajuste", "reason": "Reclasificación documentada"}
    pair = [{"account": accounts["bank_fees"], "debit": "10"}, {"account": accounts["interest_income"], "credit": "10"}]
    marta.do("ledger/entries", {**row, "lines": [pair[0], {**pair[1], "credit": "9"}]}, status=422)
    marta.do("ledger/entries", {**row, "lines": pair})
    entry = marta.list("entries", search="Ajuste")[0]
    marta.do(f"ledger/entries/{entry['id']}/reverse", {"reason": "Se registró dos veces"}, on="entries")
    act = marta.new(
        "corporate-acts", kind="dividends", date=str(TODAY), title="Reparto", amount="100000", responsible="Asamblea"
    )
    marta.attach("corporate-acts", act["id"])
    before = balance(practice, "dividends_payable")
    marta.do(f"corporate-acts/{act['id']}/post")
    assert balance(practice, "dividends_payable") == before + 100000
    assert andres.get("reports/trial_balance?until=" + str(TODAY))


def test_month_reopens_only_with_permission(who, practice):
    marta, andres = who("marta"), who("andres")
    old = date(TODAY.year - 1, 3, 1)
    p = marta.do("periods/open", {"date": str(old)})
    marta.do(f"periods/{p['id']}/step", {"step": "documents"})
    marta.do(f"periods/{p['id']}/close", {"reason": "Mes sin movimientos"})
    andres.do(f"periods/{p['id']}/reopen", {"reason": "Llegó una factura"}, status=403)
    marta.do(f"periods/{p['id']}/reopen", {"reason": "Llegó una factura"})
    assert marta.get(f"periods/{p['id']}")["status"] == "open"


def test_company_setup_people_and_rules(real, practice, who):
    from core.models import Organization

    version = Organization.objects.get(pk=real.org).version
    real.do(
        "profile",
        {"version": version, "municipality": "Río Claro", "fiscal": {"vat": "yes"}},
    )
    real.new("sites", name="Sede", municipality="Río Claro")
    real.new("cost-centers", code="ADM", name="Administración")
    real.new("bank-accounts", name="Principal", bank="Banco", account_number="1")
    real.do("tasks/not-applicable", {"code": "T082", "reason": "No tenemos laboratorio"})
    assert Organization.objects.get(pk=real.org).fiscal("vat") == "yes"
    assert Organization.objects.get(pk=practice.pk).municipality != "Río Claro"


def test_pending_data_is_completed_by_editing_the_record(who, practice):
    """Tasks that ask for a missing fact end in an edit of that same record."""
    diana, marta, elena, nora = who("diana"), who("marta"), who("elena"), who("nora")
    river = one(diana.list("projects"), code="RC-01")["id"]
    customer = one(diana.list("projects"), code="RC-01")["party"]
    person = practice_person(practice)
    chance = diana.new("opportunities", party=customer, name="Concurso", payment_form="Mensual", deadline=str(SOON))
    diana.edit("opportunities", chance["id"], requirements=[{"kind": "rup", "name": "RUP vigente", "done": True}])
    staff = diana.new("staff", project=river, person=person, profile="Apoyo", dedication="10", start=str(TODAY))
    assert diana.edit("staff", staff["id"], authorized=True)["authorized"]
    stage = diana.new("milestones", project=river, name="Entrega", due_date=str(SOON))
    diana.edit("milestones", stage["id"], done_at=str(TODAY), accepted_at=str(TODAY))
    paper = diana.new("contract-documents", project=river, name="Póliza", channel="secop")
    assert diana.edit("contract-documents", paper["id"], status="accepted")["status"] == "accepted"
    group = diana.new("ventures", name="UT Prueba", kind="ut")
    diana.edit("ventures", group["id"], status="settled")
    order = diana.list("lab-orders")[0]["id"]
    nora.new("campaigns", name="Ruta norte", date=str(TODAY), orders=[order], custody="CC-9")
    supplier = one(diana.list("bills"), number="TA-0990")["supplier"]
    assert marta.edit("parties", supplier, activity="7112", must_invoice="yes")["activity"] == "7112"
    bill = diana.new(
        "bills", supplier=supplier, number="V-1", subtotal="100", vat="19", total="119", support_type="other",
        support_reason="Prueba", no_order_reason="Compra menor", project=river,
    )  # fmt: skip
    assert marta.edit("bills", bill["id"], vat_deductible=True)["vat_deductible"]
    draft = diana.new("invoices", party=customer, date=str(TODAY), project=river)
    diana.edit("invoices", draft["id"], municipality="Valle Verde", operation_date=str(TODAY))
    diana.do(
        f"invoices/{draft['id']}/lines", {"lines": [{"description": "Informe", "quantity": "1", "unit_price": "1000"}]}
    )
    diana.attach("invoices", draft["id"], "export")
    diana.new("deductions", invoice=draft["id"], kind="income_withholding", amount="40", support="Certificado previsto")
    marta.new("fx-rates", currency="USD", date=str(TODAY), rate="4000", source="Tasa de práctica")
    worker = elena.list("employees")[0]["id"]
    sick = elena.new("payroll-events", employee=worker, kind="sick", date=str(TODAY), days="2", support="Incapacidad 1")
    assert elena.edit("payroll-events", sick["id"], recovered=True)["recovered"]
    assert elena.edit("employees", worker, end=str(TODAY), end_reason="Renuncia")["end"] == str(TODAY)


def test_a_rule_is_validated_with_its_source(who):
    marta, andres = who("marta"), who("andres")
    rule = next(r for r in marta.list("rules") if r["key"] == "tax.vat_services")
    full = marta.get(f"rules/{rule['id']}")
    keep = ("key title jurisdiction authority section published_at valid_to requires applies formula "
            "rounding exceptions examples").split()  # fmt: skip
    new = marta.new(
        "rules",
        number="N-2",
        valid_from=str(TODAY),
        source_url="https://example.invalid/norma",
        checked_at=str(TODAY),
        **{k: full[k] for k in keep if full.get(k)},
    )
    done = marta.do(f"rules/{new['id']}/verify", {"reason": "Leída en la fuente"})
    assert done["status"] == "verified"
    andres.do(f"rules/{new['id']}/verify", {"reason": "Otra vez"}, status=403)


def test_backup_from_the_screen(real):
    r = real.client.post("/api/v1/backups", '{"password": "piedra larga y segura"}', "application/json")
    assert r.status_code == 201 and r.json()["verified"]
