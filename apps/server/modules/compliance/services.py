from datetime import date
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import emit
from core.money import ZERO
from django.db.models import Sum

from modules.files.services import has_support
from modules.ledger.models import JournalLine
from modules.ledger.services import Cr, Dr, post

from .models import Filing, Obligation


def _sum(org, start, end, side, **filters):
    qs = JournalLine.objects.filter(org=org, date__gte=start, date__lte=end, **filters)
    t = qs.aggregate(d=Sum("debit"), c=Sum("credit"))
    d, c = t["d"] or ZERO, t["c"] or ZERO
    return d - c if side == "debit" else c - d


def _box(org, ob, box, label, semantic, side):
    return {
        "box": box,
        "label": label,
        "amount": f"{_sum(org, ob.start, ob.end, side, account__semantic=semantic):.2f}",
        "resource": "journal",
        "filters": {"semantic": semantic, "since": str(ob.start), "until": str(ob.end)},
    }


BOXES = {
    "vat": [
        ("A", "Ingresos por servicios del periodo", "revenue", "credit"),
        ("B", "IVA generado", "vat_payable", "credit"),
        ("C", "IVA descontable registrado", "vat_deductible", "debit"),
        ("D", "Retenciones a favor", "withholdings_receivable", "debit"),
    ],
    "withholding": [("A", "Retenciones practicadas", "withholdings_payable", "credit")],
    "income": [
        ("A", "Ingresos por servicios", "revenue", "credit"),
        ("B", "Otros ingresos", "other_income", "credit"),
        ("C", "Rendimientos financieros", "interest_income", "credit"),
        ("D", "Retenciones a favor", "withholdings_receivable", "debit"),
    ],
    "ica": [("A", "Ingresos totales en los libros", "revenue", "credit")],
    "reteica": [("A", "Retenciones practicadas (revisar las de ICA)", "withholdings_payable", "credit")],
    "simple": [("A", "Ingresos por servicios", "revenue", "credit")],
}


def prepare_filing(ob: Obligation) -> Filing:
    """Working paper from the books. Rates only enter through validated rules or a supported manual value."""
    if ob.status in ("filed", "not_applicable"):
        raise Conflict("closed_obligation", "Esta obligación ya se cerró.")
    if not (ob.start and ob.end):
        raise DomainError(
            "period_required", "Indica desde y hasta cuándo va el periodo.", fields={"start": "Completa la fecha."}
        )
    lines = [_box(ob.org, ob, *spec) for spec in BOXES.get(ob.kind, [])]
    if ob.kind in ("ica", "local_exogenous"):
        lines += municipal_income(ob.org, ob.start, ob.end)
    if not lines:
        raise DomainError(
            "no_template", "Esta obligación se prepara por fuera. Adjunta el soporte y registra el radicado."
        )
    filing, _ = Filing.objects.get_or_create(org=ob.org, obligation=ob)
    if filing.status == "reviewed":
        raise Conflict("already_reviewed", "El papel de trabajo ya se revisó.")
    filing.lines = lines
    filing.save()
    if ob.status == "open":
        ob.status = "prepared"
        ob.save()
    return filing


def municipal_income(org, start, end) -> list[dict]:
    """Income by place of performance. What has no confirmed municipality is shown, never assigned."""
    from modules.finance.models import Invoice

    rows = (
        Invoice.objects.filter(org=org, posted=True, date__gte=start, date__lte=end)
        .values("municipality")
        .annotate(s=Sum("subtotal"))
    )
    return [
        {
            "box": "Municipio",
            "label": r["municipality"] or "Sin municipio confirmado",
            "amount": f"{r['s']:.2f}",
            "resource": "invoices",
            "filters": {
                "municipality": r["municipality"],
                "date__gte": str(start),
                "date__lte": str(end),
                "posted": "true",
            },
        }
        for r in rows.order_by("municipality")
    ]


def review_filing(filing: Filing, note: str):
    from modules.finance.services import independent

    if filing.obligation.kind == "ica" and any(x["label"] == "Sin municipio confirmado" for x in filing.lines):
        raise DomainError("territory_missing", "Hay ingresos sin municipio confirmado.", next_action="Elegir municipio")
    independent(filing.org, "tax.verify", current().user, filing.created_by)
    filing.status, filing.reviewed_by, filing.note = "reviewed", current().user, note
    filing.save()
    return filing


def register_filed(ob: Obligation, receipt, day, paid):
    """Evidence of something a competent person did in the official channel."""
    if ob.status in ("filed", "not_applicable"):
        raise Conflict("closed_obligation", "Esta obligación ya se cerró.")
    if not has_support(ob):
        raise DomainError("support_missing", "Adjunta el acuse o recibo.", fields={"support": "Sube el comprobante."})
    ob.receipt, ob.filed_at, ob.paid, ob.status = receipt, day, paid, "filed"
    ob.save()
    emit("obligation.filed", ob)
    return ob


def post_act(act):
    if act.posted or act.kind not in ("dividends", "reserve", "capital") or not act.amount:
        raise Conflict("nothing_to_post", "Esta decisión no tiene un registro contable pendiente.")
    if not has_support(act):
        raise DomainError("support_missing", "Adjunta el acta firmada.", fields={"support": "Sube el acta."})
    credit = {"dividends": "dividends_payable", "reserve": "reserves", "capital": "capital"}[act.kind]
    post(act.org, act.date, act.title, [Dr("retained_earnings", act.amount), Cr(credit, act.amount)], source=act)
    act.posted = True
    act.save()
    return act


def withholding_certificates(org, start: date, end: date) -> list[dict]:
    """Withholdings we made, by supplier, straight from the books."""
    rows = (
        JournalLine.objects.filter(
            org=org, account__semantic="withholdings_payable", date__gte=start, date__lte=end, party__isnull=False
        )
        .values("party", "party__name", "party__nit")
        .annotate(c=Sum("credit"), d=Sum("debit"))
        .order_by("party__name")
    )
    return [
        {"party": r["party"], "name": r["party__name"], "nit": r["party__nit"], "amount": r["c"] - r["d"]}
        for r in rows
        if r["c"] != r["d"]
    ]


def customer_certificates(org) -> list[dict]:
    from modules.finance.models import Deduction

    kinds = ["income_withholding", "vat_withholding", "municipal_withholding"]
    rows = Deduction.objects.filter(org=org, applied=True, certificate=False, kind__in=kinds).select_related(
        "invoice__party"
    )
    return [
        {
            "id": d.pk,
            "party": str(d.invoice.party),
            "invoice": d.invoice.number,
            "kind": d.get_kind_display(),
            "amount": Decimal(d.amount),
        }
        for d in rows
    ]
