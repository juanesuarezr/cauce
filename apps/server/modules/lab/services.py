from datetime import date, timedelta
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import emit
from core.models import next_number
from core.money import ZERO, cop, money, split_exact
from django.db.models import Q, Sum

from modules.finance.models import Invoice, Note
from modules.ledger.services import Cr, Dr, post

from .models import (
    CATEGORIES,
    AllocationBatch,
    AllocationLine,
    BillableUnit,
    ChargeAllocation,
    LabQuote,
    LabQuoteLine,
    Occurrence,
    OrderCost,
    ReportVersion,
    Sample,
    ServiceItem,
    ServiceOrder,
)


def quote_total(quote) -> dict:
    """Concepts inside a package are listed but never priced again."""
    rows, total = [], ZERO
    for x in quote.lines.select_related("package").order_by("created_at"):
        amount = ZERO if x.package_id else money(x.quantity * x.price)
        total += amount
        rows.append(
            {
                "id": x.pk,
                "concept": x.concept,
                "unit": x.get_unit_display(),
                "quantity": x.quantity,
                "price": x.price,
                "amount": amount,
                "included_in": x.package.concept if x.package else None,
                "capability": x.capability,
                "capability_label": x.get_capability_display(),
            }
        )
    review = [r["concept"] for r in rows if r["capability"] in ("unknown", "no")]
    return {"lines": rows, "subtotal": total, "to_review": review}


def approve_quote(quote, evidence):
    if quote.status != "draft":
        raise Conflict("not_draft", "Esta cotización ya no es un borrador.")
    t = quote_total(quote)
    if t["to_review"]:
        raise DomainError(
            "scope_unverified",
            "Falta que calidad confirme el alcance de: " + ", ".join(t["to_review"]) + ".",
            next_action="Pide la revisión a dirección técnica.",
        )
    if t["subtotal"] <= 0:
        raise DomainError("empty_quote", "Agrega al menos un concepto con precio.")
    LabQuote.objects.filter(org=quote.org, number=quote.number, status="approved").update(status="replaced")
    quote.status, quote.approval_evidence = "approved", evidence
    quote.save()
    return quote


def copy_quote(quote):
    last = LabQuote.objects.filter(org=quote.org, number=quote.number).order_by("-revision").first().revision
    new = LabQuote.objects.create(
        org=quote.org,
        number=quote.number,
        revision=last + 1,
        party=quote.party,
        water_type=quote.water_type,
        points=quote.points,
        days=quote.days,
        valid_until=quote.valid_until,
        conditions=quote.conditions,
    )
    made = {}
    for x in quote.lines.order_by("created_at"):
        made[x.pk] = LabQuoteLine.objects.create(
            org=quote.org,
            quote=new,
            concept=x.concept,
            unit=x.unit,
            quantity=x.quantity,
            price=x.price,
            package=made.get(x.package_id),
            capability=x.capability,
            capability_evidence=x.capability_evidence,
        )
    return new


def open_from_quote(order: ServiceOrder):
    """Bring approved concepts into the order. Internal orders keep them without a sale price."""
    if order.items.exists():
        raise Conflict("already_loaded", "La orden ya tiene conceptos.")
    if not order.quote or order.quote.status != "approved":
        raise Conflict("quote_not_approved", "La cotización debe estar aprobada.")
    made = {}
    for x in order.quote.lines.order_by("created_at"):
        made[x.pk] = ServiceItem.objects.create(
            org=order.org,
            order=order,
            concept=x.concept,
            unit=x.unit,
            package=made.get(x.package_id),
            price=ZERO if order.kind == "internal" else x.price,
            quoted=x.quantity,
            authorized=x.quantity,
        )
    return order


def add_samples(order, codes: list[str], point="", campaign=None):
    clean = [c.strip() for c in codes if c.strip()]
    if len(set(clean)) != len(clean):
        raise DomainError("repeated_codes", "Hay códigos repetidos en la lista.")
    taken = Sample.objects.filter(org=order.org, code__in=clean).values_list("code", flat=True)
    if taken:
        raise Conflict("sample_exists", "Estos códigos ya existen: " + ", ".join(taken) + ".")
    return [Sample.objects.create(org=order.org, order=order, code=c, point=point, campaign=campaign) for c in clean]


def receive_sample(sample, status, by, reason, at):
    if status in ("rejected", "missing") and not reason:
        raise DomainError(
            "reason_required", "Explica la novedad de la muestra.", fields={"exception": "Escribe el motivo."}
        )
    sample.status, sample.received_by, sample.exception, sample.received_at = status, by, reason, at
    sample.save()
    if status != "accepted":
        emit("sample.exception", sample)
    return sample


def decide_sample(sample, decision, note):
    if sample.status not in ("rejected", "missing"):
        raise Conflict("no_exception", "Esta muestra no tiene una novedad por decidir.")
    sample.decision, sample.decision_note = decision, note
    sample.save()
    return sample


def add_cost(order, category, description, amount, source=None, day=None):
    """Upsert by source, so the invoice that replaces an estimate updates it instead of adding a second cost."""
    key = {"source_model": source._meta.label_lower, "source_id": source.pk} if source is not None else {}
    found = OrderCost.objects.filter(order=order, **key).first() if key else None
    if found:
        found.amount, found.description, found.category = amount, description, category
        found.save()
        return found
    return OrderCost.objects.create(
        org=order.org,
        order=order,
        category=category,
        description=description[:300],
        amount=amount,
        date=day or date.today(),
        **key,
    )


def decide_occurrence(occ: Occurrence, decision, evidence):
    if occ.kind in ("control", "repeat") and decision == "charge":
        raise DomainError(
            "internal_work",
            "Un control o una repetición interna no se le cobra al cliente.",
            next_action="Si el cliente pidió más trabajo, regístralo como ampliación.",
        )
    if decision == "charge" and (not evidence or occ.price <= 0):
        raise DomainError(
            "approval_missing",
            "Para cobrar se necesita la aprobación del cliente y el precio.",
            fields={"evidence": "Indica quién aprobó, cuándo y cómo."},
        )
    if BillableUnit.objects.filter(occurrence=occ, billed__gt=0).exists():
        raise Conflict("already_billed", "Este adicional ya se cobró.")
    occ.decision, occ.evidence, occ.decided_by = decision, evidence, current().user
    occ.save()
    return occ


def occurrence_cost(occ: Occurrence):
    category = "quality" if occ.kind in ("control", "repeat") else "staff"
    if occ.cost is not None:
        add_cost(occ.order, category, str(occ), occ.cost, occ)


def release_report(report: ReportVersion, authorized_by, day, proof):
    if report.status != "draft":
        raise Conflict("not_draft", "Esta versión ya se autorizó.")
    if report.number > 1 and not report.change_reason:
        raise DomainError(
            "reason_required", "Explica por qué cambia el informe.", fields={"change_reason": "Escribe el motivo."}
        )
    for old in ReportVersion.objects.filter(order=report.order, code=report.code, status="current"):
        old.status = "replaced"
        old.save()
    report.status, report.authorized_by, report.released_by = "current", authorized_by, current().user
    report.delivered_at, report.delivery_proof = day, proof
    report.save()
    order = ServiceOrder.objects.get(pk=report.order_id)
    if order.status in ("open", "field", "lab"):
        order.status = "reported"
        order.save()
    emit("report.delivered", report)
    return report


# --- Billing -------------------------------------------------------------------------------------------------------
def billing_rows(order: ServiceOrder) -> list[dict]:
    """What can be charged and, for everything else, why not."""
    delivered = order.reports.filter(status="current", delivered_at__isnull=False).exists()
    blocked = ""
    if order.kind == "internal":
        blocked = "Este trabajo se incluirá en el costo del proyecto. No se creará otra venta."
    elif not delivered:
        blocked = "Falta entregar el informe autorizado."
    elif order.acceptance_required and not order.accepted_at:
        blocked = "El contrato exige la aceptación del cliente."
    rows = []
    for item in order.items.select_related("package").order_by("created_at"):
        unit = BillableUnit.objects.filter(item=item).first()
        billed = unit.billed if unit else Decimal(0)
        eligible = min(item.authorized, item.reported)
        why = blocked
        if item.package_id:
            eligible, why = Decimal(0), f"Ya está incluido en «{item.package.concept}»."
        elif not why and item.reported > item.authorized:
            why = "Se hizo más de lo autorizado. El exceso no se cobra sin aprobación."
        elif not why and item.reported < item.authorized:
            why = "Se cobra solo lo reportado."
        left = Decimal(0) if (blocked or item.package_id) else max(eligible - billed, Decimal(0))
        rows.append(
            _row(
                "item",
                item,
                item.concept,
                item.get_unit_display(),
                item.authorized,
                eligible,
                billed,
                left,
                item.price,
                why,
                f"Informe y autorización de la orden {order.number}",
                included=bool(item.package_id),
            )
        )
    for occ in order.occurrences.order_by("created_at"):
        unit = BillableUnit.objects.filter(occurrence=occ).first()
        billed = unit.billed if unit else Decimal(0)
        ok = occ.decision == "charge" and occ.kind == "extra"
        why = blocked or (
            ""
            if ok
            else {"pending": "Falta decidir quién asume este costo."}.get(
                occ.decision, "La empresa asume el costo. No se cobra."
            )
        )
        eligible = occ.quantity if ok else Decimal(0)
        left = Decimal(0) if blocked else eligible - billed
        rows.append(
            _row(
                "occurrence",
                occ,
                occ.description,
                occ.get_kind_display(),
                eligible,
                eligible,
                billed,
                left,
                occ.price,
                why,
                occ.evidence,
            )
        )
    return rows


def _row(kind, obj, name, unit, authorized, eligible, billed, left, price, why, support, included=False):
    return {
        "kind": kind,
        "id": obj.pk,
        "description": name,
        "unit": unit,
        "authorized": authorized,
        "eligible": eligible,
        "included": included,
        "billed": billed,
        "to_bill": left,
        "price": price,
        "amount": money(left * price),
        "exclusion": why,
        "support": support,
    }


def bill_order(order: ServiceOrder, wanted: list[dict] | None = None) -> Invoice:
    from modules.finance.services import set_lines

    if order.kind == "internal":
        raise Conflict(
            "internal_order",
            "Este trabajo se incluirá en el costo del proyecto. No se creará otra venta.",
            next_action="Ver proyecto",
        )
    rows = {str(r["id"]): r for r in billing_rows(order)}
    wanted = wanted or [{"id": k, "quantity": r["to_bill"]} for k, r in rows.items() if r["to_bill"] > 0]
    lines, takes = [], []
    for w in wanted:
        row = rows.get(str(w["id"]))
        if row is None:
            raise DomainError("unknown_unit", "Ese concepto no pertenece a esta orden.")
        if w["quantity"] <= 0 or w["quantity"] > row["to_bill"]:
            charge = (
                ChargeAllocation.objects.filter(Q(unit__item=row["id"]) | Q(unit__occurrence=row["id"]))
                .select_related("invoice")
                .last()
            )
            raise Conflict(
                "unit_already_billed" if charge else "unit_not_billable",
                f"«{row['description']}» ya está en {charge.invoice}."
                if charge
                else row["exclusion"] or "No hay cantidad por cobrar.",
                existing={"resource": "invoices", "id": str(charge.invoice_id)} if charge else None,
            )
        lines.append(
            {
                "description": f"{row['description']} · orden {order.number}",
                "quantity": w["quantity"],
                "unit_price": row["price"],
            }
        )
        takes.append((row, w["quantity"]))
    if not lines:
        charge = ChargeAllocation.objects.filter(unit__order=order).select_related("invoice").last()
        if charge:
            raise Conflict(
                "unit_already_billed",
                f"Todo lo autorizado ya está en {charge.invoice}.",
                existing={"resource": "invoices", "id": str(charge.invoice_id)},
            )
        raise Conflict(
            "nothing_to_bill",
            next((r["exclusion"] for r in rows.values() if r["exclusion"]), "No hay conceptos por cobrar."),
        )
    today = date.today()
    report = order.reports.filter(status="current").order_by("-delivered_at").first()
    inv = Invoice.objects.create(
        org=order.org,
        party=order.party,
        order=order,
        date=today,
        due_date=today + timedelta(days=order.credit_days),
        municipality=order.municipality,
        operation_date=report.delivered_at if report else None,
    )
    set_lines(inv, lines)
    for row, quantity in takes:
        target = {row["kind"] + "_id": row["id"]}
        unit = BillableUnit.objects.filter(**target).first() or BillableUnit(
            org=order.org, order=order, description=row["description"], **target
        )
        unit.billed += quantity
        unit.save()
        ChargeAllocation.objects.create(
            unit=unit, invoice=inv, quantity=quantity, amount=money(quantity * row["price"])
        )
    return inv


def discard_invoice(inv: Invoice):
    """Drop an unissued draft and free its units for a new one."""
    if inv.prep_status not in ("draft", "ready"):
        raise Conflict("invoice_issued", "Una factura emitida no se descarta. Corrígela con una nota.")
    for c in inv.lab_charges.select_related("unit"):
        c.unit.billed -= c.quantity
        c.unit.save()
    inv.lab_charges.all().delete()
    inv.prep_status, inv.claim = "void", None
    inv.save()
    return inv


# --- Cost ----------------------------------------------------------------------------------------------------------
def order_costs(order: ServiceOrder) -> dict:
    costs = list(order.costs.all().order_by("category", "date", "created_at"))
    pending = [str(c) for c in costs if c.amount is None]
    names = dict(CATEGORIES)
    by = {k: {"label": v, "amount": ZERO, "pending": False, "items": []} for k, v in names.items()}
    for c in costs:
        by[c.category]["amount"] += c.amount or ZERO
        by[c.category]["pending"] |= c.amount is None
        by[c.category]["items"].append(
            {
                "id": c.pk,
                "description": c.description,
                "amount": c.amount,
                "date": c.date,
                "source_model": c.source_model,
                "source_id": c.source_id,
            }
        )
    total = sum((c.amount or ZERO for c in costs), ZERO)
    samples = order.samples.filter(status="accepted").count()
    out = {
        "order": order.pk,
        "kind": order.kind,
        "categories": by,
        "total": total,
        "pending": pending,
        "samples": samples,
        "per_sample": None,
        "per_sample_note": "",
        "revenue": None,
        "result": None,
        "margin": None,
        "margin_note": "",
        "budget": order.budget,
        "variance": None if order.budget is None or pending else total - order.budget,
        "transferred": order.transferred,
        "to_transfer": total - order.transferred if order.kind == "internal" else ZERO,
    }
    if not samples:
        out["per_sample_note"] = "Sin muestras"
    elif pending:
        out["per_sample_note"] = "Costo pendiente"
    else:
        out["per_sample"] = money(total / samples)
    if order.kind == "internal":
        out |= {"revenue": ZERO, "margin_note": "No aplica. Es costo asignado al proyecto."}
        return out
    invoices = Invoice.objects.filter(order=order).exclude(prep_status="void")
    notes = Note.objects.filter(invoice__order=order, posted=True).aggregate(s=Sum("subtotal"))["s"] or ZERO
    revenue = (invoices.aggregate(s=Sum("subtotal"))["s"] or ZERO) - notes
    out["revenue"], out["revenue_provisional"] = revenue, invoices.filter(posted=False).exists()
    if pending:
        out["margin_note"] = "Falta conocer un costo: " + "; ".join(pending)
    elif not revenue:
        out["margin_note"] = "Sin ingreso"
    elif not costs:
        out["margin_note"] = "Sin costos registrados"
    else:
        out["result"] = revenue - total
        out["margin"] = ((revenue - total) / revenue).quantize(Decimal("0.0001"))
    return out


def transfer_internal(order: ServiceOrder, day: date):
    """Move the order's cost to its project once. Later costs move only the difference."""
    if order.kind != "internal":
        raise Conflict("not_internal", "Solo las órdenes de nuestros proyectos llevan su costo al proyecto.")
    c = order_costs(order)
    if c["pending"]:
        raise DomainError(
            "cost_pending",
            "Falta conocer un costo: " + "; ".join(c["pending"]),
            next_action="Registra el valor o una estimación.",
        )
    delta = c["to_transfer"]
    if delta == 0:
        raise Conflict(
            "already_transferred",
            f"El costo de {cop(order.transferred)} ya está en el proyecto.",
            existing={"resource": "projects", "id": str(order.project_id)},
        )
    pair = [
        Dr("internal_lab", abs(delta), project=order.project, order=order),
        Cr("internal_lab_transfer", abs(delta), order=order, cost_center=order.cost_center),
    ]
    if delta < 0:
        pair = [
            Dr("internal_lab_transfer", -delta, order=order, cost_center=order.cost_center),
            Cr("internal_lab", -delta, project=order.project, order=order),
        ]
    post(
        order.org,
        day,
        f"Trabajo de laboratorio para {order.project}",
        pair,
        source=order,
        purpose=f"internal-{order.version}",
    )
    order.transferred = c["total"]
    order.save()
    return order


def allocate(
    org, *, name, category, amount, basis, source_key, targets: list[dict], day, account=None, basis_version="1"
):
    """Split a shared cost exactly once. Shares always add up to the original amount."""
    if existing := AllocationBatch.objects.filter(org=org, source_key=source_key).first():
        raise Conflict(
            "already_allocated",
            f"Este costo ya se repartió: {existing.name}.",
            existing={"resource": "allocations", "id": str(existing.pk)},
        )
    if not targets or sum((t["weight"] for t in targets), Decimal(0)) <= 0:
        raise DomainError("no_basis", "No hay una base válida para repartir. El costo queda pendiente de distribución.")
    targets = sorted(targets, key=lambda t: str((t.get("order") or t.get("project") or t.get("cost_center")).pk))
    shares = split_exact(amount, [t["weight"] for t in targets])
    batch = AllocationBatch.objects.create(
        org=org,
        name=name,
        category=category,
        amount=amount,
        basis=basis,
        basis_version=basis_version,
        source_key=source_key,
        date=day,
        account=account,
    )
    entry = []
    for t, share in zip(targets, shares, strict=True):
        dims = {k: t.get(k) for k in ("order", "project", "cost_center")}
        AllocationLine.objects.create(batch=batch, weight=t["weight"], amount=share, **dims)
        if dims["order"]:
            add_cost(dims["order"], category, f"Reparto: {name}", share, batch, day)
        entry.append(Dr(account, share, **dims))
    if account:  # Same account on both sides: the company's total cost does not move.
        post(org, day, f"Reparto de {name} por {basis}", entry + [Cr(account, amount)], source=batch)
    return batch


def new_order_number(org):
    return next_number(org, "order", "OS-")
