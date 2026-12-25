from datetime import date
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import emit
from core.money import ZERO, cop, money
from django.db.models import F, Sum

from modules.files.services import has_support
from modules.finance.models import Bill, Deduction, Expense, Invoice, PurchaseOrder
from modules.ledger.models import Accrual, JournalLine
from modules.ledger.services import Cr, Dr, post

from .models import ClaimLine, ContractVersion, OfferLine, OfferVersion, ProgressClaim, Project, RevenueRecognition

# A factor that covers a concept already contains it; charging it again as a line would double the cost.
FACTOR_COVERAGE = {"benefits": "Prestaciones y aportes", "indirect": "Costos indirectos", "margin": "Utilidad"}


def offer_totals(offer: OfferVersion) -> dict:
    rows, by_kind = [], {}
    for x in offer.lines.all().order_by("created_at"):
        amount = money(x.quantity * x.rate * x.dedication / 100 * x.periods)
        by_kind[x.kind] = by_kind.get(x.kind, ZERO) + amount
        rows.append({"id": x.pk, "kind": x.get_kind_display(), "description": x.description, "amount": amount})
    staff = by_kind.get("staff", ZERO)
    loaded = money(staff * offer.factor)
    direct = sum((v for k, v in by_kind.items() if k != "staff"), ZERO)
    warnings = [
        f"El factor ya cubre «{FACTOR_COVERAGE[k]}» y también lo agregaste aparte."
        for k in offer.factor_covers
        if k in by_kind
    ]
    if offer.margin and "margin" in offer.factor_covers:
        warnings.append("El factor ya incluye la utilidad y también agregaste un porcentaje.")
    cost = loaded + direct
    profit = money(cost * offer.margin / 100)
    subtotal = cost + profit
    reimbursable = by_kind.get("reimbursable", ZERO)
    return {
        "lines": rows,
        "by_kind": by_kind,
        "staff_base": staff,
        "staff_loaded": loaded,
        "direct": direct,
        "profit": profit,
        "subtotal": subtotal,
        "vat": offer.vat,
        "total": subtotal + offer.vat,
        "reimbursable": reimbursable,
        "warnings": warnings,
        # Two different questions: profit over sales and markup over cost.
        "margin_on_sales": None if not subtotal else (profit / subtotal).quantize(Decimal("0.0001")),
        "markup_on_cost": None if not cost else (profit / cost).quantize(Decimal("0.0001")),
    }


def copy_offer(offer: OfferVersion) -> OfferVersion:
    last = offer.opportunity.offers.order_by("-number").first().number
    new = OfferVersion.objects.create(
        org=offer.org,
        opportunity=offer.opportunity,
        number=last + 1,
        factor=offer.factor,
        vat=offer.vat,
        factor_covers=offer.factor_covers,
        margin=offer.margin,
        notes=offer.notes,
    )
    for x in offer.lines.all().order_by("created_at"):
        OfferLine.objects.create(
            org=offer.org,
            offer=new,
            kind=x.kind,
            description=x.description,
            quantity=x.quantity,
            rate=x.rate,
            dedication=x.dedication,
            periods=x.periods,
            unit=x.unit,
            source=x.source,
        )
    return new


def approve_offer(offer):
    if offer.status != "draft":
        raise Conflict("not_draft", "Esta versión ya no es un borrador.")
    totals = offer_totals(offer)
    if totals["warnings"]:
        raise DomainError(
            "double_count", " ".join(totals["warnings"]), next_action="Quita la línea repetida o ajusta el factor."
        )
    if totals["subtotal"] <= 0:
        raise DomainError("empty_offer", "Agrega al menos un componente con valor.")
    for old in offer.opportunity.offers.filter(status="approved"):
        old.status = "replaced"
        old.save()
    offer.status = "approved"
    offer.save()
    return offer


def convert_offer(offer, data) -> Project:
    if offer.status != "approved":
        raise Conflict("not_approved", "Solo una versión aprobada se convierte en contrato.")
    totals = offer_totals(offer)
    project = Project.objects.create(
        org=offer.org,
        code=data["code"],
        name=data.get("name") or offer.opportunity.name,
        party=offer.opportunity.party,
        offer=offer,
        municipality=data.get("municipality", ""),
        contract_number=data.get("contract_number", ""),
        start=data.get("start"),
        end=data.get("end"),
        budget={k: f"{v:.2f}" for k, v in totals["by_kind"].items()}
        | {"total_cost": f"{totals['staff_loaded'] + totals['direct']:.2f}"},
    )
    ContractVersion.objects.create(
        org=offer.org,
        project=project,
        kind="initial",
        value=totals["subtotal"],
        status="draft",
        new_end=data.get("end"),
        description=f"Oferta versión {offer.number}",
    )
    offer.status = "converted"
    offer.save()
    offer.opportunity.status = "won"
    offer.opportunity.save()
    return project


def approve_change(change: ContractVersion):
    if change.status == "approved":
        raise Conflict("already_approved", "Este cambio ya está firmado.")
    if change.kind == "extra":
        raise DomainError("extra_not_contract", "Un trabajo extra no aumenta el contrato. Registra la adición firmada.")
    if not has_support(change):
        raise DomainError(
            "support_missing", "Adjunta el documento firmado.", fields={"support": "Sube el contrato u otrosí."}
        )
    project = Project.objects.get(pk=change.project_id)
    if change.kind == "reduction" and change.value > 0:
        change.value = -change.value
    if project.contract_value + change.value < project.claimed:
        raise Conflict(
            "below_claimed", f"Ya hay actas por {cop(project.claimed)}. El contrato no puede quedar por debajo."
        )
    change.status, change.approved_by = "approved", current().user
    change.save()
    if change.new_end:
        project.end = change.new_end
    project.status = {"suspension": "suspended", "restart": "active"}.get(change.kind, project.status)
    project.save()
    emit("contract.changed", change)
    return change


def set_claim_lines(claim: ProgressClaim, lines: list[dict]):
    if claim.status not in ("draft", "rejected"):
        raise Conflict("claim_locked", "Esta acta ya se envió a validación.")
    claim.lines.all().delete()
    total = ZERO
    for x in lines:
        item = x.get("item")
        previous = ZERO
        if item:
            done = (
                ClaimLine.objects.filter(item=item)
                .exclude(claim=claim)
                .exclude(claim__status__in=["draft", "rejected"])
            )
            previous = done.aggregate(s=Sum("quantity"))["s"] or Decimal(0)
            if previous + x["quantity"] > item.quantity:
                raise DomainError(
                    "quantity_exceeded",
                    f"«{item}» tiene {item.quantity.normalize():f} contratadas y ya van {previous.normalize():f} en actas anteriores.",
                )
        rate = item.rate if item else x["rate"]
        amount = money(x["quantity"] * rate)
        ClaimLine.objects.create(
            claim=claim,
            item=item,
            description=item.description if item else x["description"],
            previous=previous,
            quantity=x["quantity"],
            rate=rate,
            amount=amount,
        )
        total += amount
    claim.subtotal = total
    claim.save()
    return claim


def claim_check(claim) -> dict:
    """Cap uses signed changes only. Unsigned additions are shown but never used."""
    project = claim.project
    before = project.claims.exclude(pk=claim.pk).exclude(status__in=["draft", "rejected"])
    used = before.aggregate(s=Sum("subtotal"))["s"] or ZERO
    cap = project.contract_value
    pending = (
        project.changes.filter(status="draft", kind__in=["addition", "adjustment"]).aggregate(s=Sum("value"))["s"]
        or ZERO
    )
    excess = used + claim.subtotal - cap
    return {
        "cap": cap,
        "claimed_before": used,
        "this_claim": claim.subtotal,
        "remaining": cap - used - claim.subtotal,
        "excess": max(excess, ZERO),
        "unsigned_changes": pending,
    }


def submit_claim(claim):
    from modules.finance.services import advance_available

    if claim.status not in ("draft", "rejected"):
        raise Conflict("not_draft", "Esta acta ya se envió.")
    if claim.subtotal <= 0:
        raise DomainError("empty_claim", "El acta debe tener valor.", fields={"subtotal": "Registra lo ejecutado."})
    if claim.project.status == "suspended":
        raise Conflict(
            "contract_suspended", "El contrato está suspendido. Registra el reinicio firmado antes de cobrar."
        )
    check = claim_check(claim)
    if check["excess"]:
        hint = (
            f" Hay cambios sin firmar por {cop(check['unsigned_changes'])} que todavía no cuentan."
            if check["unsigned_changes"]
            else ""
        )
        raise Conflict(
            "contract_cap",
            f"El acta supera el contrato por {cop(check['excess'])}.{hint}",
            next_action="Reduce el acta o registra el otrosí firmado.",
            excess=f"{check['excess']:.2f}",
        )
    if claim.advance_amount:
        if not claim.advance:
            raise DomainError(
                "advance_required", "Elige el anticipo que se descuenta.", fields={"advance": "Elige el anticipo."}
            )
        if claim.advance.party_id != claim.project.party_id or claim.advance_amount > advance_available(claim.advance):
            raise Conflict(
                "advance_exceeded", f"Del anticipo solo quedan {cop(advance_available(claim.advance))} disponibles."
            )
    if (claim.income_withholding or claim.municipal_withholding) and not claim.withholding_support:
        raise DomainError(
            "support_missing", "Indica el sustento de las retenciones.", fields={"withholding_support": "Escríbelo."}
        )
    if claim.expected_cash < 0:
        raise DomainError("negative_cash", "Los descuentos superan el valor del acta.")
    claim.status, claim.submitted_by = "review", current().user
    claim.save()
    return claim


def approve_claim(claim):
    if claim.status != "review":
        raise Conflict("not_in_review", "Esta acta no está por validar.")
    if claim_check(claim)["excess"]:
        raise Conflict("contract_cap", "El contrato cambió y esta acta ya lo supera.")
    claim.status = "approved"
    claim.save()
    emit("claim.approved", claim)
    return claim


def accept_claim(claim, day: date, note: str):
    if claim.status != "approved":
        raise Conflict("not_approved", "Primero debe validarla la dirección del proyecto.")
    claim.status, claim.accepted_at, claim.acceptance_note = "accepted", day, note
    claim.save()
    emit("claim.accepted", claim)
    return claim


def invoice_claim(claim) -> Invoice:
    """One claim, one invoice draft, with its supported deductions carried over."""
    from datetime import timedelta

    from modules.finance.services import set_lines

    existing = Invoice.objects.filter(claim=claim).first()
    if existing:
        raise Conflict(
            "already_invoiced",
            "Esta acta ya tiene una factura.",
            existing={"resource": "invoices", "id": str(existing.pk)},
        )
    if claim.status not in ("approved", "accepted"):
        raise Conflict("not_approved", "El acta debe estar aprobada para cobrarla.")
    project, today = claim.project, date.today()
    inv = Invoice.objects.create(
        org=claim.org,
        party=project.party,
        project=project,
        claim=claim,
        date=today,
        operation_date=claim.end,
        due_date=today + timedelta(days=project.payment_days),
        municipality=project.municipality,
        vat_basis=claim.vat_basis,
    )
    set_lines(
        inv,
        [
            {
                "description": f"Acta {claim.number} de {project.name}",
                "quantity": Decimal(1),
                "unit_price": claim.subtotal,
            }
        ],
    )
    inv.vat, inv.total = claim.vat, claim.subtotal + claim.vat
    inv.save()
    inv.lines.update(vat=claim.vat)
    for kind, amount, support, extra in [
        ("advance", claim.advance_amount, f"Amortización del acta {claim.number}", {"advance": claim.advance}),
        ("income_withholding", claim.income_withholding, claim.withholding_support, {}),
        (
            "municipal_withholding",
            claim.municipal_withholding,
            claim.withholding_support,
            {"municipality": project.municipality},
        ),
        (
            "contract_guarantee",
            claim.guarantee,
            "Garantía pactada en el contrato",
            {"release_condition": project.guarantee_terms},
        ),
    ]:
        if amount:
            Deduction.objects.create(org=claim.org, invoice=inv, kind=kind, amount=amount, support=support, **extra)
    return inv


def recognize(rec: RevenueRecognition):
    if rec.posted:
        raise Conflict("already_posted", "Este ingreso ya se reconoció.")
    if not rec.reliable:
        raise DomainError(
            "needs_judgement",
            "Si el avance no se puede estimar con fiabilidad, se necesita una evaluación profesional.",
            next_action="Documenta la evaluación antes de reconocer el ingreso.",
        )
    billed = Invoice.objects.filter(project=rec.project, posted=True).aggregate(s=Sum("subtotal"))["s"] or ZERO
    if recognized(rec.project) + rec.amount > max(rec.project.contract_value, billed):
        raise Conflict("over_contract", "El ingreso acumulado superaría el valor firmado del contrato.")
    dims = {"party": rec.project.party, "project": rec.project}
    post(
        rec.org,
        rec.date,
        f"Ingreso por avance {rec.project}: {rec.basis}",
        [Dr("unbilled", rec.amount, **dims), Cr("revenue", rec.amount, **dims)],
        source=rec,
    )
    rec.posted = True
    rec.save()
    return rec


def recognized(project, until=None) -> Decimal:
    qs = JournalLine.objects.filter(org=project.org, project=project, account__kind="income")
    if until:
        qs = qs.filter(date__lte=until)
    t = qs.aggregate(c=Sum("credit"), d=Sum("debit"))
    return (t["c"] or ZERO) - (t["d"] or ZERO)


def cost(project, until=None) -> Decimal:
    qs = JournalLine.objects.filter(org=project.org, project=project, account__kind__in=["cost", "expense"])
    if until:
        qs = qs.filter(date__lte=until)
    t = qs.aggregate(c=Sum("credit"), d=Sum("debit"))
    return (t["d"] or ZERO) - (t["c"] or ZERO)


def commitments(project) -> Decimal:
    """Ordered but not yet a cost. What a bill, estimate or payroll already recognized is excluded."""
    total = ZERO
    for po in PurchaseOrder.objects.filter(project=project, status__in=["open", "received"]):
        billed = Bill.objects.filter(purchase_order=po, status="posted").aggregate(s=Sum("subtotal"))["s"] or ZERO
        total += max(po.amount - billed, ZERO)
    waiting = Bill.objects.filter(project=project, status__in=["draft", "review", "returned"], purchase_order=None)
    return total + (waiting.aggregate(s=Sum("subtotal"))["s"] or ZERO)


def financials(project, until=None) -> dict:
    """Six independent measures at one cutoff, each with the records that explain it."""
    until = until or date.today()
    claims = project.claims.filter(end__lte=until)
    invoices = Invoice.objects.filter(project=project, posted=True, date__lte=until)
    executed = claims.exclude(status="rejected").aggregate(s=Sum("subtotal"))["s"] or ZERO
    accepted = claims.filter(status="accepted").aggregate(s=Sum("subtotal"))["s"] or ZERO
    from modules.finance.models import SettlementLine

    lines = SettlementLine.objects.filter(
        invoice__project=project, settlement__status="confirmed", settlement__date__lte=until
    )
    cash = lines.filter(kind="cash").aggregate(s=Sum("amount"))["s"] or ZERO
    notes = (
        invoices.filter(notes__posted=True, notes__date__lte=until).aggregate(s=Sum(F("notes__subtotal")))["s"] or ZERO
    )
    billed = (invoices.aggregate(s=Sum("subtotal"))["s"] or ZERO) - notes
    receivable = sum((i.balance for i in invoices), ZERO)
    spent, committed, rest = cost(project, until), commitments(project), project.estimate_to_complete
    income = recognized(project, until)
    contract = project.contract_value
    budget = Decimal(project.budget["total_cost"]) if project.budget.get("total_cost") else None
    final = None if rest is None else spent + committed + rest
    link = {"project": str(project.pk)}
    return {
        "until": until,
        "contract": {
            "initial": project.changes.filter(kind="initial", status="approved").aggregate(s=Sum("value"))["s"] or ZERO,
            "approved_changes": project.changes.filter(status="approved")
            .exclude(kind="initial")
            .aggregate(s=Sum("value"))["s"]
            or ZERO,
            "current": contract,
            "claimed": project.claimed,
            "remaining": contract - project.claimed,
            "unsigned": project.changes.filter(status="draft").exclude(kind="extra").aggregate(s=Sum("value"))["s"]
            or ZERO,
        },
        "measures": [
            {"key": "executed", "label": "Trabajo ejecutado", "value": executed, "resource": "claims", "filters": link},
            {
                "key": "accepted",
                "label": "Trabajo aceptado por el cliente",
                "value": accepted,
                "resource": "claims",
                "filters": link | {"status": "accepted"},
            },
            {
                "key": "recognized",
                "label": "Ingreso en los libros",
                "value": income,
                "resource": "journal",
                "filters": link | {"kind": "income"},
            },
            {
                "key": "billed",
                "label": "Facturado antes de impuestos",
                "value": billed,
                "resource": "invoices",
                "filters": link | {"posted": "true"},
            },
            {
                "key": "receivable",
                "label": "Por cobrar",
                "value": receivable,
                "resource": "invoices",
                "filters": link | {"posted": "true"},
            },
            {"key": "cash", "label": "Dinero recibido", "value": cash, "resource": "settlements", "filters": link},
        ],
        "cost": {
            "spent": spent,
            "committed": committed,
            "to_complete": rest,
            "final": final,
            "budget": budget,
            "result": income - spent,
            "margin": None if not income else ((income - spent) / income).quantize(Decimal("0.0001")),
            "expected_margin": None
            if final is None or not contract
            else ((contract - final) / contract).quantize(Decimal("0.0001")),
        },
        "open_accruals": Accrual.objects.filter(project=project, status="open").count(),
        "expenses_waiting": Expense.objects.filter(project=project, status="review").count(),
    }


def liquidity_indexes(f: dict) -> list[dict]:
    """Tender indexes. A zero denominator is explained, never replaced by a favourable number."""
    get = lambda k: Decimal(str(f[k])) if f.get(k) not in (None, "") else None  # noqa: E731
    specs = [
        ("Liquidez", "current_assets", "current_liabilities", "Activo corriente ÷ pasivo corriente"),
        ("Endeudamiento", "liabilities", "assets", "Pasivo total ÷ activo total"),
        ("Cobertura de intereses", "operating_income", "interest", "Utilidad operacional ÷ gastos de intereses"),
        ("Rentabilidad del patrimonio", "operating_income", "equity", "Utilidad operacional ÷ patrimonio"),
        ("Rentabilidad del activo", "operating_income", "assets", "Utilidad operacional ÷ activo total"),
    ]
    out = []
    for name, top, bottom, formula in specs:
        a, b = get(top), get(bottom)
        value, note = None, ""
        if a is None or b is None:
            note = "Faltan cifras para calcularlo."
        elif b == 0:
            note = "El denominador es cero. Revisa en el pliego cómo se evalúa este caso."
        else:
            value = (a / b).quantize(Decimal("0.0001"))
        out.append({"name": name, "formula": formula, "value": value, "note": note})
    return out


def propose_deductions(claim) -> dict:
    """Suggested amounts from the contract terms, for the person to confirm."""
    p = claim.project
    return {
        "advance_amount": money(claim.subtotal * p.advance_rate / 100),
        "guarantee": money(claim.subtotal * p.guarantee_rate / 100),
    }
