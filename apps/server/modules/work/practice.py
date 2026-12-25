"""The fictional company used to learn: one reproducible data set, isolated from every real company."""

import io
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal as D
from uuid import NAMESPACE_URL, uuid5

from core.context import acting
from core.jobs import drain
from core.models import CostCenter, Grant, Membership, Organization, Site, User
from django.apps import apps
from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

from modules.files import services as files
from modules.files.storage import store
from modules.finance import services as fin
from modules.finance.bank import ensure_ledger_account
from modules.finance.models import Advance, BankAccount, BankAccountVersion, Bill, Party
from modules.inventory import services as stock
from modules.inventory.models import Equipment, Item, Maintenance
from modules.lab import services as lab
from modules.lab.models import Campaign, LabQuote, LabQuoteLine, Occurrence, ReportVersion, ServiceOrder
from modules.payroll.models import Employee, PayrollEvent, PayrollRun
from modules.projects import services as proj
from modules.projects.models import (
    ContractDocument,
    ContractItem,
    ContractVersion,
    Milestone,
    OfferLine,
    OfferVersion,
    Opportunity,
    ProgressClaim,
    Project,
    StaffAssignment,
)

from .automation import install

NIT = "900999001"
PEOPLE = {
    "diana": ("Diana Rojas", ["administracion"]),
    "marta": ("Marta Quintero", ["contabilidad"]),
    "andres": ("Andrés Páez", ["gerencia"]),
    "luisa": ("Luisa Ramos", ["tesoreria"]),
    "camilo": ("Camilo Ortiz", ["direccion_proyecto"]),
    "nora": ("Nora Vélez", ["laboratorio"]),
    "ivan": ("Iván Duarte", ["calidad"]),
    "elena": ("Elena Ruiz", ["talento_humano"]),
}
FISCAL = {
    "regime": "ordinary",
    "vat": "yes",
    "withholding_agent": "yes",
    "self_withholding": "no",
    "large_taxpayer": "no",
    "vat_period": "bimonthly",
    "accounting_group": "group2",
    "statutory_auditor": "no",
    "foreign_assets": "no",
    "exchange": "no",
    "group_control": "no",
}


def anchor() -> date:
    """Everything hangs from the first day of this month, so the story always looks recent."""
    return date.today().replace(day=1)


# --- Sample files --------------------------------------------------------------------------------------------------
SUPPLIER = ("901555210", "Topografía Andina SAS")
BILL = {"number": "TA-1048", "subtotal": D("4200000.00"), "vat": D("798000.00"), "total": D("4998000.00")}


def bill_xml(
    nit=SUPPLIER[0],
    name=SUPPLIER[1],
    number=BILL["number"],
    day=None,
    due=None,
    subtotal=BILL["subtotal"],
    vat=BILL["vat"],
    total=BILL["total"],
    text="Levantamiento topográfico del acueducto veredal",
    note="",
) -> bytes:
    """A synthetic UBL invoice. The CUFE says 'practica', so no one can mistake it for an official one."""
    day = day or anchor() + timedelta(days=2)
    due = due or day + timedelta(days=30)
    cufe = "practica" + uuid5(NAMESPACE_URL, f"{nit}{number}").hex * 2
    ns = 'xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"'

    def party(tag, n, label):
        return f"<cac:{tag}><cac:Party><cac:PartyTaxScheme><cbc:RegistrationName>{label}</cbc:RegistrationName><cbc:CompanyID>{n}</cbc:CompanyID></cac:PartyTaxScheme></cac:Party></cac:{tag}>"

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice {ns}><cbc:ID>{number}</cbc:ID><cbc:UUID>{cufe}</cbc:UUID><cbc:IssueDate>{day}</cbc:IssueDate><cbc:DueDate>{due}</cbc:DueDate><cbc:Note>{note or "Documento de práctica, sin validez fiscal"}</cbc:Note><cbc:DocumentCurrencyCode>COP</cbc:DocumentCurrencyCode>
{party("AccountingSupplierParty", nit, name)}{party("AccountingCustomerParty", NIT, "Río Claro Servicios Técnicos SAS")}
<cac:TaxTotal><cbc:TaxAmount currencyID="COP">{vat}</cbc:TaxAmount></cac:TaxTotal>
<cac:LegalMonetaryTotal><cbc:TaxExclusiveAmount currencyID="COP">{subtotal}</cbc:TaxExclusiveAmount><cbc:PayableAmount currencyID="COP">{total}</cbc:PayableAmount></cac:LegalMonetaryTotal>
<cac:InvoiceLine><cac:Item><cbc:Description>{text}</cbc:Description></cac:Item></cac:InvoiceLine></Invoice>""".encode()


def _printed(value: D) -> str:
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def bill_pdf(
    nit=SUPPLIER[0],
    name=SUPPLIER[1],
    number=BILL["number"],
    day=None,
    due=None,
    subtotal=BILL["subtotal"],
    vat=BILL["vat"],
    total=BILL["total"],
    extra="",
) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    day = day or anchor() + timedelta(days=2)
    due = due or day + timedelta(days=30)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)
    y = 780
    for size, line in [
        (16, name),
        (11, f"NIT: {nit}"),
        (11, "Práctica, sin validez fiscal"),
        (13, f"Factura de venta No. {number}"),
        (11, f"Fecha de emisión: {day}"),
        (11, f"Vencimiento: {due}"),
        (11, "Cliente: Río Claro Servicios Técnicos SAS"),
        (11, "Concepto: Levantamiento topográfico del acueducto veredal"),
        (11, f"Subtotal: $ {_printed(subtotal)}"),
        (11, f"IVA: $ {_printed(vat)}"),
        (12, f"Total a pagar: $ {_printed(total)}"),
        (11, extra),
    ]:
        c.setFont("Helvetica", size)
        c.drawString(60, y, line)
        y -= 30
    c.save()
    return buf.getvalue()


def statement_csv(second=False) -> bytes:
    a = anchor()
    rows = [("Fecha", "Descripción", "Referencia", "Valor", "ID")]
    first = (a + timedelta(days=9), "ABONO ALCALDIA DE VALLE VERDE ACTA 1", "RV-101", "25000000,00", "B-9001")
    if second:
        rows += [
            first,
            (a + timedelta(days=16), "ABONO ALCALDIA DE VALLE VERDE SALDO", "RV-101", "1200000,00", "B-9003"),
        ]
    else:
        rows += [first, (a + timedelta(days=10), "COMISION TRANSFERENCIAS", "", "-18500,00", "B-9002")]
    return (
        "\ufeff" + "\n".join(";".join(x.isoformat() if isinstance(x, date) else x for x in r) for r in rows) + "\n"
    ).encode()


def sample_files() -> dict:
    zero = "\ufeffcodigo;punto\n" + "\n".join(f"EJ-{i:02d};Punto {i}" for i in range(1, 11))
    return {
        "factura-xml": ("factura-topografia.xml", "Factura electrónica de un proveedor", bill_xml()),
        "factura-pdf": (
            "factura-topografia.pdf",
            "La misma factura en PDF, para ver cómo se reconoce la copia",
            bill_pdf(),
        ),
        "extracto-1": ("extracto-semana-2.csv", "Extracto donde falta dinero de un cobro", statement_csv()),
        "extracto-2": (
            "extracto-semana-3.csv",
            "Extracto con el resto del cobro y un movimiento repetido",
            statement_csv(True),
        ),
        "muestras": ("codigos-muestras.csv", "Diez códigos de muestra para pegar en una orden", zero.encode()),
    }


# --- Company -------------------------------------------------------------------------------------------------------
def open_practice(owner: User) -> Organization:
    found = Membership.objects.filter(user=owner, org__mode="practice", active=True).select_related("org").first()
    return found.org if found else _build(owner)


def reset(owner: User) -> Organization:
    for m in Membership.objects.filter(user=owner, org__mode="practice").select_related("org"):
        wipe(m.org)
    return _build(owner)


def wipe(org: Organization, closing_account=False):
    """Remove one practice company, including its append-only history.
    A real one goes only with the account of the last person in it."""
    if not org.practice and not closing_account:
        raise PermissionError("Only practice data can be wiped")
    paths = {Organization: "pk"}
    pending = [m for m in apps.get_models(include_auto_created=True) if m is not Organization]
    order = []
    for _ in range(6):  # breadth first: rows with an org, then their children, then grandchildren
        layer = {}
        for m in pending:
            for f in m._meta.concrete_fields:
                if f.is_relation and f.related_model in paths and f.related_model is not User:
                    parent = paths[f.related_model]
                    layer[m] = f.name if parent == "pk" else f"{f.name}__{parent}"
                    break
        if not layer:
            break
        paths |= layer
        order.append(layer)
        pending = [m for m in pending if m not in layer]
    from modules.files.models import StoredFile

    disk = [settings.FILES_DIR / p for p in StoredFile.objects.filter(org=org).values_list("path", flat=True)]
    # Foreign keys are deferred to the end of the transaction, so only children-before-parents lookups matter.
    for layer in reversed(order):
        for m, path in layer.items():
            ids = list(models.QuerySet(m).filter(**{path: org.pk}).values_list("pk", flat=True))
            for i in range(0, len(ids), 500):
                models.QuerySet(m).filter(pk__in=ids[i : i + 500])._raw_delete("default")
    models.QuerySet(Organization).filter(pk=org.pk)._raw_delete("default")
    transaction.on_commit(lambda: [p.unlink(missing_ok=True) for p in disk])


def _build(owner: User) -> Organization:
    from modules.compliance.engine import load_library
    from modules.ledger.services import install_chart

    org = Organization.objects.create(
        name="Río Claro Servicios Técnicos",
        legal_name="Río Claro Servicios Técnicos SAS",
        nit=NIT,
        mode="practice",
        municipality="Valle Verde",
        lines=["hydraulic", "environmental", "supervision", "lab"],
        fiscal_profile={
            k: {"value": v, "confirmed_by": "Datos de práctica", "confirmed_at": timezone.now().isoformat()}
            for k, v in FISCAL.items()
        },
        policies={"second_approval_over": "50000000"},
    )
    Membership.objects.create(org=org, user=owner, roles=["gerencia", "tecnico"])
    who = {}
    for key, (name, roles) in PEOPLE.items():
        user, new = User.objects.get_or_create(username=f"practica-{owner.pk}-{key}", defaults={"display_name": name})
        if new:
            user.set_unusable_password()
            user.save()
        who[key] = Membership.objects.create(org=org, user=user, roles=roles)
    # In the story Diana also imports statements; it is an explicit grant, visible in Personas.
    Grant.objects.bulk_create(Grant(membership=who["diana"], capability=c) for c in ("bank.import", "bank.match"))
    org.policies["default_persona"] = str(who["diana"].pk)
    org.save()

    @contextmanager
    def as_(key):
        with acting(org=org, user=who[key].user, membership=who[key], origin="práctica"):
            yield

    with as_("marta"):
        install_chart(org)
        load_library(org)
        install(org)
    _story(org, who, as_)
    return org


def _story(org, who, as_):
    a = anchor()
    new = lambda model, **kw: model.objects.create(org=org, **kw)  # noqa: E731
    party = lambda name, nit, **kw: new(Party, name=name, nit=nit, municipality="Valle Verde", **kw)  # noqa: E731

    with as_("diana"):
        new(
            Site, name="Sede principal", municipality="Valle Verde", address="Calle 10 # 4-20", local_registry="VV-7781"
        )
        cc = {
            k: new(CostCenter, code=c, name=n, line=line)
            for k, c, n, line in [
                ("adm", "100", "Administración", "other"),
                ("con", "200", "Consultoría", "hydraulic"),
                ("lab", "300", "Laboratorio", "lab"),
            ]
        }
        alcaldia = party(
            "Alcaldía de Valle Verde",
            "890999002",
            is_customer=True,
            is_public=True,
            withholding_agent="yes",
            portal="Ventanilla única",
            email="pagos@valleverde.example",
        )
        lacteos = party(
            "Lácteos La Pradera SAS",
            "901555300",
            is_customer=True,
            withholding_agent="yes",
            email="pagos@lapradera.example",
        )
        topo = party(
            SUPPLIER[1],
            SUPPLIER[0],
            is_supplier=True,
            must_invoice="yes",
            activity="7112",
            email="cartera@topoandina.example",
        )
        reactivos = party(
            "Reactivos del Centro SAS", "901555411", is_supplier=True, must_invoice="yes", activity="4664"
        )
        externo = party("Laboratorio Aliado SAS", "901555522", is_supplier=True, must_invoice="yes", activity="7120")
        bank = new(BankAccount, name="Cuenta principal", bank="Banco de Práctica", account_number="000123456")
        savings = new(BankAccount, name="Cuenta de ahorros", bank="Banco de Práctica", account_number="000987654")
        cash = new(BankAccount, name="Caja menor", bank="Efectivo", account_number="caja", kind="petty_cash")
        for b in (bank, savings, cash):
            ensure_ledger_account(b)
        for p, number in ((topo, "111222333"), (reactivos, "444555666"), (externo, "777888999")):
            new(
                BankAccountVersion,
                party=p,
                bank="Banco de Práctica",
                kind="savings",
                account_number=number,
                holder_id=p.nit,
            )
    with as_("luisa"):
        for acc in BankAccountVersion.objects.filter(org=org):
            fin.verify_account(acc, "Certificación bancaria de práctica")

    from modules.ledger.services import Cr, Dr, post

    with as_("marta"):
        post(
            org,
            a - timedelta(days=60),
            "Saldos de apertura de práctica",
            [
                Dr(bank.ledger_account, D("48000000")),
                Dr(savings.ledger_account, D("12000000")),
                Dr(cash.ledger_account, D("600000")),
                Cr("capital", D("60600000")),
            ],
        )

    # Story 2: consulting contract with an advance and one accepted progress claim.
    with as_("camilo"):
        opp = new(
            Opportunity,
            name="Diseño del acueducto veredal",
            party=alcaldia,
            responsible=who["camilo"].user,
            modality="Concurso de méritos",
            payment_form="Actas mensuales",
            deadline=a - timedelta(days=75),
        )
        offer = new(
            OfferVersion,
            opportunity=opp,
            factor=D("2.2"),
            factor_covers=["benefits", "indirect", "margin"],
            vat=D("19000000"),
        )
        for desc, qty, rate, ded, months in [
            ("Dirección", 1, "9000000", 50, 4),
            ("Ingeniería hidráulica", 2, "5000000", 100, 2),
        ]:
            new(
                OfferLine,
                offer=offer,
                kind="staff",
                description=desc,
                quantity=D(qty),
                rate=D(rate),
                dedication=D(ded),
                periods=D(months),
                unit="mes",
                source="Tarifas de práctica",
            )
        new(
            OfferLine,
            offer=offer,
            kind="subcontract",
            description="Topografía",
            quantity=D(1),
            rate=D("16400000"),
            unit="global",
            source="Cotización de práctica",
        )
    with as_("andres"):
        proj.approve_offer(offer)
    with as_("camilo"):
        project = proj.convert_offer(
            offer,
            {
                "code": "RC-01",
                "name": "Diseño del acueducto veredal",
                "municipality": "Valle Verde",
                "contract_number": "CM-014",
                "start": a - timedelta(days=50),
                "end": a + timedelta(days=100),
            },
        )
        project.director, project.cost_center, project.supervisor = (
            who["camilo"].user,
            cc["con"],
            "Supervisión de la Alcaldía",
        )
        project.guarantee_rate, project.advance_rate, project.guarantee_terms = (
            D(5),
            D(20),
            "Se devuelve con el acta de liquidación",
        )
        project.save()
        project.team.add(who["diana"].user)
        second = new(
            Project,
            code="RC-02",
            name="Interventoría de la planta de tratamiento",
            party=alcaldia,
            municipality="Valle Verde",
            cost_center=cc["con"],
            director=who["camilo"].user,
            contract_number="IN-007",
            start=a - timedelta(days=20),
            end=a + timedelta(days=160),
            supervisor="Supervisión de la Alcaldía",
        )
        new(
            ContractVersion,
            project=second,
            kind="initial",
            value=D("60000000"),
            new_end=second.end,
            description="Contrato inicial",
            effective=second.start,
        )
        for c in ContractVersion.objects.filter(org=org, status="draft"):
            files.attach(
                c,
                store(org, "contrato-firmado.pdf", bill_pdf(extra=f"Contrato de práctica {c.project.code}")),
                "support",
            )
    with as_("andres"):
        for c in ContractVersion.objects.filter(org=org, status="draft"):
            proj.approve_change(c)
    project.refresh_from_db()
    with as_("camilo"):
        item = new(
            ContractItem,
            project=project,
            description="Avance del diseño",
            unit="porcentaje",
            quantity=D(100),
            rate=(project.contract_value / 100).quantize(D("0.01")),
        )
        new(
            Milestone,
            project=project,
            name="Informe de diagnóstico",
            due_date=a - timedelta(days=5),
            billing_percent=D(30),
            done_at=a - timedelta(days=6),
            accepted_at=a - timedelta(days=1),
        )
        new(
            Milestone,
            project=project,
            name="Diseños preliminares",
            due_date=date.today() + timedelta(days=12),
            billing_percent=D(40),
            requirements="Planos y memorias firmados",
        )
        for i, (n, st) in enumerate(
            [
                ("Informe mensual", "delivered"),
                ("Planilla de aportes", "pending"),
                ("Certificado de cumplimiento", "pending"),
            ],
            1,
        ):
            new(ContractDocument, project=project, name=n, position=i, status=st, responsible="Diana Rojas")
    with as_("diana"):
        adv = new(
            Advance,
            party=alcaldia,
            project=project,
            nature="advance",
            basis="Cláusula de anticipo del contrato CM-014",
            date=a - timedelta(days=40),
            amount=D("20000000"),
            bank_account=bank,
        )
        fin.post_advance(adv)
        claim = new(
            ProgressClaim,
            project=project,
            number=1,
            start=a - timedelta(days=45),
            end=a - timedelta(days=2),
            vat=D("5700000"),
            vat_basis="Servicio gravado, definido por contabilidad (práctica)",
            advance=adv,
            advance_amount=D("6000000"),
            guarantee=D("1500000"),
            income_withholding=D("1800000"),
            municipal_withholding=D("200000"),
            withholding_support="Valores informados por el cliente en la orden de pago",
        )
        proj.set_claim_lines(
            claim,
            [{"description": "Informe de diagnóstico y avance del diseño", "quantity": D(1), "rate": D("30000000")}],
        )
        proj.submit_claim(claim)
    with as_("camilo"):
        proj.approve_claim(claim)
    with as_("diana"):
        proj.accept_claim(claim, a - timedelta(days=1), "Acta firmada por la supervisión")
        inv = proj.invoice_claim(claim)
        inv.date, inv.due_date = a + timedelta(days=1), a + timedelta(days=31)
        inv.save()
        fin.prepare_invoice(inv)
    with as_("marta"):
        fin.register_issued(inv, "RV-101", "", "none", a + timedelta(days=1))
    with as_("camilo"):
        draft = new(
            ProgressClaim,
            project=project,
            number=2,
            start=a - timedelta(days=1),
            end=a + timedelta(days=28),
            advance=adv,
        )
        proj.set_claim_lines(draft, [{"item": item, "quantity": D(20)}])

    # Story 1: an older bill from the same supplier went to the other project, so the suggestion is wrong on purpose.
    with as_("diana"):
        old = new(
            Bill,
            supplier=topo,
            number="TA-0990",
            date=a - timedelta(days=30),
            due_date=date.today() + timedelta(days=5),
            subtotal=D("1500000"),
            vat=D("285000"),
            total=D("1785000"),
            project=second,
            description="Visita de reconocimiento",
            no_order_reason="Compra menor",
        )
        files.attach(
            old,
            store(org, "conformidad-visita.pdf", bill_pdf(number="TA-0990", extra="Recibido a conformidad")),
            "conformity",
        )
        fin.submit_bill(old)
        late = new(
            Bill,
            supplier=reactivos,
            number="RE-310",
            date=a - timedelta(days=4),
            due_date=a + timedelta(days=26),
            subtotal=D("160000"),
            vat=D("30400"),
            total=D("190400"),
            cost_center=cc["lab"],
            description="Reactivos para ensayos",
            no_order_reason="Reposición mensual",
        )
        files.attach(
            late,
            store(org, "recibido-reactivos.pdf", bill_pdf(number="RE-310", extra="Recibido en almacén")),
            "conformity",
        )
    with as_("marta"):
        fin.post_bill(old)

    _lab(org, who, as_, new, a, cc, alcaldia, lacteos, project, externo)
    _people(org, as_, new, a, cc, project, party)
    drain(org=org)


def _lab(org, who, as_, new, a, cc, alcaldia, lacteos, project, externo):
    costs = [
        ("field", "Visita de campo", "450000"),
        ("staff", "Horas de laboratorio", "500000"),
        ("supplies", "Insumos", "320000"),
        ("third", "Ensayo en laboratorio aliado", "240000"),
        ("quality", "Repetición y controles internos", "90000"),
        ("equipment", "Uso de equipos", "150000"),
        ("indirect", "Indirectos del laboratorio", "200000"),
    ]
    with as_("diana"):
        quote = new(
            LabQuote,
            number="COT-021",
            party=lacteos,
            water_type="waste",
            points=10,
            days=1,
            valid_until=a + timedelta(days=30),
            conditions="Las repeticiones por causa del laboratorio no se cobran. Todo adicional exige aprobación escrita.",
        )
        pack = new(
            LabQuoteLine,
            quote=quote,
            concept="Paquete de agua residual por muestra",
            unit="package",
            quantity=D(10),
            price=D("300000"),
            capability="own",
            capability_evidence="Alcance interno de práctica",
        )
        for c in ("Demanda química de oxígeno", "Sólidos suspendidos"):
            new(
                LabQuoteLine,
                quote=quote,
                concept=c,
                unit="test",
                quantity=D(10),
                package=pack,
                capability="own",
                capability_evidence="Alcance interno de práctica",
            )
        lab.approve_quote(quote, "Correo del cliente aceptando la cotización")
    orders = []
    with as_("nora"):
        for kind, extra in (
            ("external", {"party": lacteos, "quote": quote}),
            ("internal", {"project": project, "quote": quote}),
        ):
            o = new(
                ServiceOrder,
                number=lab.new_order_number(org),
                kind=kind,
                municipality="Valle Verde",
                water_type="waste",
                date=a + timedelta(days=1),
                due_date=a + timedelta(days=12),
                cost_center=cc["lab"],
                budget=D("2000000"),
                **extra,
            )
            lab.open_from_quote(o)
            for s in lab.add_samples(
                o, [f"{'EXT' if kind == 'external' else 'INT'}-{i:02d}" for i in range(1, 11)], "Vertimiento"
            ):
                lab.receive_sample(s, "accepted", "Nora Vélez", "", timezone.now())
            for item in o.items.all():
                item.received = item.processed = item.reported = D(10)
                item.save()
            for cat, desc, amount in costs:
                lab.add_cost(o, cat, desc, D(amount), day=a + timedelta(days=5))
            orders.append(o)
        ext, internal = orders
        new(
            Occurrence,
            order=ext,
            kind="extra",
            description="Análisis adicional de grasas y aceites pedido por el cliente",
            quantity=D(1),
            price=D("50000"),
        )
        new(
            Occurrence,
            order=ext,
            kind="repeat",
            description="Repetición de un ensayo por control interno",
            quantity=D(1),
        )
        trip = new(
            Campaign,
            name="Salida a La Pradera",
            date=a + timedelta(days=2),
            route="Valle Verde, vereda La Pradera",
            responsible="Nora Vélez",
            vehicle="Camioneta 1",
            custody="CC-118",
            done=True,
        )
        trip.orders.add(ext)
        items = {}
        for code, name, unit, minimum in (
            ("REA-01", "Reactivo de oxígeno", "unidad", 20),
            ("EMP-02", "Botella estéril", "unidad", 30),
        ):
            items[code] = new(Item, code=code, name=name, unit=unit, minimum=D(minimum))
        stock.stock_in(
            org,
            item=items["REA-01"],
            lot="L-220",
            quantity=D(20),
            unit_cost=D(8000),
            day=a - timedelta(days=4),
            expires=date.today() + timedelta(days=45),
        )
        stock.stock_in(
            org,
            item=items["EMP-02"],
            lot="B-018",
            quantity=D(60),
            unit_cost=D(3000),
            day=a - timedelta(days=4),
            expires=None,
        )
    with as_("ivan"):
        for o in orders:
            r = new(ReportVersion, order=o, code=f"INF-{o.number}")
            r.samples.set(o.samples.all())
            lab.release_report(r, "Iván Duarte", a + timedelta(days=11), "Entregado por correo con acuse")
        eq = new(
            Equipment,
            serial="PH-2201",
            name="Medidor de pH",
            custodian="Nora Vélez",
            location="Laboratorio",
            cost=D("3600000"),
            life_months=60,
            available_from=a - timedelta(days=200),
        )
        new(
            Maintenance,
            equipment=eq,
            kind="calibration",
            due_date=date.today() + timedelta(days=20),
            budget=D("280000"),
        )
    with as_("marta"):
        lab.transfer_internal(ServiceOrder.objects.get(pk=internal.pk), a + timedelta(days=12))


def _people(org, as_, new, a, cc, project, party):
    with as_("elena"):
        for name, nit, position, salary, where, share in (
            ("Paula Mejía", "52999101", "Ingeniera hidráulica", "4000000", project, 60),
            ("Raúl Cano", "79999102", "Técnico de laboratorio", "2200000", None, 0),
        ):
            person = party(name, nit, is_employee=True)
            new(
                Employee,
                party=person,
                position=position,
                start=a - timedelta(days=300),
                salary=D(salary),
                cost_center=cc["con"] if where else cc["lab"],
                health_provider="EPS de práctica",
                pension_fund="Fondo de práctica",
                severance_fund="Fondo de práctica",
            )
            new(
                BankAccountVersion,
                party=person,
                bank="Banco de Práctica",
                kind="savings",
                account_number=nit[::-1],
                holder_id=nit,
            )
            if where:
                new(
                    StaffAssignment,
                    project=where,
                    person=person,
                    profile="Especialista hidráulica",
                    dedication=D(share),
                    start=a - timedelta(days=50),
                    authorized=True,
                )
        worker = Employee.objects.get(org=org, party__nit="79999102")
        new(
            PayrollEvent,
            employee=worker,
            kind="overtime",
            date=a + timedelta(days=6),
            amount=D("120000"),
            support="Autorizado por la dirección técnica",
        )
        new(PayrollRun, year=a.year, month=a.month)
