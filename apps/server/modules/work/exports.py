"""CSV, XLSX and PDF outputs. Text that a spreadsheet could run as a formula is neutralized."""

import csv
import io
from datetime import date, datetime
from decimal import Decimal
from xml.sax.saxutils import escape

from core.models import audit
from core.money import cop
from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import Font
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

DANGER = ("=", "+", "-", "@", "\t", "\r")
INK, MUTED, GREEN, LINE = (
    colors.HexColor("#172C29"),
    colors.HexColor("#485E59"),
    colors.HexColor("#09634D"),
    colors.HexColor("#C9D3D0"),
)


def safe(value):
    """A leading apostrophe makes spreadsheets read the cell as text."""
    if isinstance(value, str) and value.startswith(DANGER):
        return "'" + value
    return value


def as_text(value, kind="text"):
    if value is None or value == "":
        return ""
    if kind == "money":
        return f"{value:.2f}"
    if kind == "percent":
        return f"{value * 100:.2f}".rstrip("0").rstrip(".")
    if isinstance(value, date | datetime):
        return value.isoformat()
    return safe(str(value))


def respond(content, name, mime):
    out = HttpResponse(content, content_type=mime)
    out["Content-Disposition"] = f'attachment; filename="{name}"'
    out["X-Content-Type-Options"] = "nosniff"
    return out


def to_csv(columns, rows):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow([safe(c["label"]) for c in columns])
    for r in rows:
        w.writerow([as_text(r.get(c["key"]), c["type"]) for c in columns])
    return ("\ufeff" + buf.getvalue()).encode()


def to_xlsx(title, columns, rows):
    wb = Workbook(write_only=False)
    ws = wb.active
    ws.title = "".join(c for c in title if c not in "[]:*?/\\")[:31]
    ws.append([safe(c["label"]) for c in columns])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws.freeze_panes = "B2"
    for r in rows:
        values = []
        for c in columns:
            v = r.get(c["key"])
            values.append(v if isinstance(v, Decimal | int | date) and not isinstance(v, bool) else as_text(v))
        ws.append(values)
        for cell, c in zip(ws[ws.max_row], columns, strict=True):
            if c["type"] == "money":
                cell.number_format = "#,##0.00"
            elif c["type"] == "percent":
                cell.number_format = "0.0%"
            if r.get("level"):
                cell.font = Font(bold=True)
    for i, c in enumerate(columns):
        ws.column_dimensions[ws.cell(1, i + 1).column_letter].width = 44 if c["key"] == "label" else 18
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=8.5, leading=11.5, textColor=MUTED)
TITLE = ParagraphStyle("title", parent=BODY, fontName="Helvetica-Bold", fontSize=17, leading=21, spaceAfter=4)
HEAD = ParagraphStyle(
    "head", parent=BODY, fontName="Helvetica-Bold", fontSize=11, leading=15, spaceBefore=12, spaceAfter=4
)
RIGHT = ParagraphStyle("right", parent=BODY, alignment=2)
MARK = ParagraphStyle("mark", parent=BODY, fontName="Helvetica-Bold", textColor=colors.HexColor("#804000"))


def show(value, kind):
    if value is None or value == "":
        return ""
    if kind == "money":
        return cop(value)
    if kind == "percent":
        return f"{(value * 100).quantize(Decimal('0.1'))} %".replace(".", ",")
    if isinstance(value, date):
        return f"{value:%d/%m/%Y}"
    return str(value)


def _p(text, style=BODY):
    return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)


def table(columns, rows, total=None, widths=None):
    numeric = {"money", "percent", "number"}
    data = [[_p(c["label"], SMALL) for c in columns]]
    marks = []
    for r in [*rows, *([{**total, "level": "total"}] if total else [])]:
        if r.get("level"):
            marks.append(len(data))
        data.append([_p(show(r.get(c["key"]), c["type"]), RIGHT if c["type"] in numeric else BODY) for c in columns])
    t = Table(data, colWidths=widths, repeatRows=1)
    style = [
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, INK),
        ("LINEBELOW", (0, 1), (-1, -1), 0.3, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    style += [("BACKGROUND", (0, i), (-1, i), colors.HexColor("#EDF2F0")) for i in marks]
    t.setStyle(TableStyle(style))
    return t


def to_pdf(org, title, blocks, subtitle="", wide=False):
    """blocks: strings, ("head", text) or flowables."""
    buf = io.BytesIO()
    size = landscape(A4) if wide else A4
    doc = SimpleDocTemplate(
        buf,
        pagesize=size,
        leftMargin=42,
        rightMargin=42,
        topMargin=42,
        bottomMargin=46,
        title=title,
        author=org.legal_name or org.name,
    )
    story = [_p(org.legal_name or org.name, SMALL), _p(title, TITLE)]
    if subtitle:
        story.append(_p(subtitle, SMALL))
    if org.practice:
        story.append(_p("Práctica, sin validez fiscal", MARK))
    story.append(Spacer(1, 10))
    for b in blocks:
        story.append(_p(b[1], HEAD) if isinstance(b, tuple) else _p(b) if isinstance(b, str) else b)

    def footer(canvas, d):
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        mark = "Práctica, sin validez fiscal · " if org.practice else ""
        canvas.drawString(42, 28, f"{mark}Generado con Cauce el {datetime.now():%d/%m/%Y %H:%M}")
        canvas.drawRightString(size[0] - 42, 28, f"Página {d.page}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


MIMES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


def export_report(org, data, fmt):
    columns, rows, tot = data["columns"], data["rows"], data.get("total")
    full = [*rows, *([{**tot, "level": "total"}] if tot else [])]
    period = (f"Del {data['since']:%d/%m/%Y} al " if data.get("since") else "Al ") + f"{data['until']:%d/%m/%Y}"
    audit("report.export", None, report=data["key"], format=fmt, until=str(data["until"]))
    if fmt == "csv":
        body = to_csv(columns, full)
    elif fmt == "xlsx":
        body = to_xlsx(data["title"], columns, full)
    else:
        body = to_pdf(
            org,
            data["title"],
            [table(columns, rows, tot), Spacer(1, 8), data.get("note") or data["explain"]],
            period,
            wide=len(columns) > 5,
        )
    return respond(body, f"{data['key']}-{data['until']}.{fmt}", MIMES[fmt])


# --- Business documents --------------------------------------------------------------------------------------------
def _c(key, label, kind="text"):
    return {"key": key, "label": label, "type": kind}


DESC, QTY, PRICE, AMOUNT = (
    _c("d", "Concepto"),
    _c("q", "Cantidad", "number"),
    _c("p", "Precio", "money"),
    _c("a", "Valor", "money"),
)


def _facts(pairs):
    return "\n".join(f"{k}: {v}" for k, v in pairs if v not in (None, ""))


def _n(value):
    return f"{value.normalize():f}"


def invoice_pdf(inv):
    lines = [
        {"d": x.description, "q": _n(x.quantity), "p": x.unit_price, "a": x.amount} for x in inv.lines.order_by("id")
    ]
    steps = [
        {"d": "Valor antes de impuestos", "a": inv.subtotal},
        {"d": "IVA informado", "a": inv.vat},
        {"d": "Total", "a": inv.total, "level": "t"},
    ]
    steps += [
        {"d": f"Menos: {d.get_kind_display().lower()} ({d.support})", "a": -d.amount}
        for d in inv.deductions.order_by("created_at")
    ]
    cash = inv.total - sum((d.amount for d in inv.deductions.all()), Decimal(0))
    title = f"Factura {inv.number}" if inv.number else "Borrador de factura"
    head = _facts(
        [
            ("Cliente", inv.party),
            ("NIT", inv.party.nit),
            ("Fecha", f"{inv.date:%d/%m/%Y}"),
            ("Vence", inv.due_date and f"{inv.due_date:%d/%m/%Y}"),
            ("Proyecto", inv.project),
            ("Orden", inv.order),
            ("Municipio del servicio", inv.municipality),
            ("CUFE", inv.cufe),
        ]
    )
    note = (
        "Este documento es un resumen de trabajo. El original oficial es el XML validado."
        if inv.prep_status == "issued"
        else "Borrador. No es una factura emitida."
    )
    return title, [
        head,
        ("head", "Conceptos"),
        table([DESC, QTY, PRICE, AMOUNT], lines),
        ("head", "Cuánto se cobra"),
        table([DESC, AMOUNT], steps, {"d": "Lo que debe llegar al banco", "a": cash}),
        Spacer(1, 8),
        note,
    ]


def claim_pdf(c):
    lines = [
        {
            "d": x.description,
            "prev": _n(x.previous),
            "q": _n(x.quantity),
            "acc": _n(x.previous + x.quantity),
            "p": x.rate,
            "a": x.amount,
        }
        for x in c.lines.order_by("id")
    ]
    cols = [
        DESC,
        _c("prev", "Antes", "number"),
        _c("q", "Esta acta", "number"),
        _c("acc", "Acumulado", "number"),
        _c("p", "Tarifa", "money"),
        AMOUNT,
    ]
    steps = [
        {"d": "IVA informado", "a": c.vat},
        {"d": "Menos: anticipo", "a": -c.advance_amount},
        {"d": "Menos: retención de renta", "a": -c.income_withholding},
        {"d": "Menos: retención de ICA", "a": -c.municipal_withholding},
        {"d": "Menos: garantía", "a": -c.guarantee},
    ]
    p = c.project
    head = _facts(
        [
            ("Cliente", p.party),
            ("Contrato", p.contract_number),
            ("Periodo", f"{c.start:%d/%m/%Y} a {c.end:%d/%m/%Y}"),
            ("Estado", c.get_status_display()),
            ("Valor vigente del contrato", cop(p.contract_value)),
            ("Acumulado en actas", cop(p.claimed)),
            ("Supervisor", p.supervisor),
        ]
    )
    return f"Acta {c.number} · {p}", [
        head,
        ("head", "Trabajo de esta acta"),
        table(cols, lines, {"d": "Valor antes de IVA", "a": c.subtotal}),
        ("head", "Liquidación"),
        table([DESC, AMOUNT], steps, {"d": "Lo que debe llegar al banco", "a": c.expected_cash}),
    ]


def offer_pdf(o):
    from modules.projects.services import offer_totals

    t = offer_totals(o)
    # The proposal shows prices, never internal warnings or the multiplier's composition.
    rows = [
        {
            "d": f"{x.get_kind_display()}: {x.description}",
            "q": _n(x.quantity),
            "a": x.quantity * x.rate * x.dedication / 100 * x.periods * (o.factor if x.kind == "staff" else 1),
        }
        for x in o.lines.order_by("created_at")
    ]
    rows = [{**r, "a": r["a"].quantize(Decimal("0.01"))} for r in rows]
    listed = sum((r["a"] for r in rows), Decimal(0))
    if t["subtotal"] != listed:
        rows.append({"d": "Administración y utilidad", "q": "", "a": t["subtotal"] - listed})
    op = o.opportunity
    head = _facts(
        [
            ("Para", op.party),
            ("Modalidad", op.modality),
            ("Forma de pago", op.payment_form),
            ("Fecha límite", f"{op.deadline:%d/%m/%Y}"),
        ]
    )
    return f"Propuesta económica · {op.name}", [
        head,
        ("head", "Componentes"),
        table([DESC, QTY, AMOUNT], rows, {"d": "Valor antes de impuestos", "a": t["subtotal"]}),
        Spacer(1, 8),
        f"IVA informado: {cop(o.vat)}. Total: {cop(t['subtotal'] + o.vat)}.",
        o.notes,
    ]


def quote_pdf(q):
    from modules.lab.services import quote_total

    rows = [
        {
            "d": x.concept + (" (incluido en el paquete)" if x.package_id else ""),
            "u": x.get_unit_display(),
            "q": _n(x.quantity),
            "p": None if x.package_id else x.price,
            "a": None if x.package_id else x.quantity * x.price,
        }
        for x in q.lines.order_by("created_at")
    ]
    head = _facts(
        [
            ("Cliente", q.party),
            ("Tipo de agua", q.get_water_type_display()),
            ("Puntos", q.points),
            ("Jornadas", q.days),
            ("Válida hasta", q.valid_until and f"{q.valid_until:%d/%m/%Y}"),
        ]
    )
    pending = q.lines.filter(capability="unknown").exists()
    blocks = [
        head,
        ("head", "Conceptos"),
        table(
            [DESC, _c("u", "Unidad"), QTY, PRICE, AMOUNT],
            rows,
            {"d": "Valor antes de impuestos", "a": quote_total(q)["subtotal"]},
        ),
    ]
    blocks += [("head", "Condiciones"), q.conditions or "Sin condiciones registradas."]
    if pending:
        blocks.append(
            "Hay conceptos cuyo alcance técnico está por confirmar. Esta cotización no los presenta como acreditados."
        )
    return f"Cotización {q.number} versión {q.revision}", blocks


def payslip_pdf(s):
    rows = [
        {
            "d": x["label"],
            "k": {"earning": "Devengado", "deduction": "Descuento"}.get(x["kind"], x["kind"]),
            "a": Decimal(x["amount"]),
        }
        for x in s.lines
        if x["kind"] in ("earning", "deduction")
    ]
    head = _facts(
        [
            ("Persona", s.employee.party),
            ("Documento", s.employee.party.nit),
            ("Cargo", s.employee.position),
            ("Nómina", s.run),
        ]
    )
    return f"Desprendible de {s.employee.party}", [
        head,
        table([DESC, _c("k", "Tipo"), AMOUNT], rows, {"d": "Neto a pagar", "a": s.net}),
    ]


def payment_pdf(p):
    rows = [{"d": str(x.bill), "a": x.amount} for x in p.lines.select_related("bill__supplier")] or [
        {"d": p.concept, "a": p.amount}
    ]
    b = p.beneficiary
    head = _facts(
        [
            ("Beneficiario", p.party),
            ("NIT o cédula", p.party.nit),
            ("Banco", b.bank),
            ("Cuenta", f"{b.get_kind_display()} {b.account_number}"),
            ("Titular", b.holder_id),
            ("Sale de", p.bank_account),
            ("Estado", p.get_status_display()),
        ]
    )
    signed = [f"{a.user} · {a.at:%d/%m/%Y %H:%M}" for a in p.approvals.filter(valid=True).select_related("user")]
    return f"Instrucción de pago {p.number}", [
        head,
        table([DESC, AMOUNT], rows, {"d": "Total", "a": p.amount}),
        ("head", "Aprobaciones en Cauce"),
        "\n".join(signed) or "Sin aprobación registrada. Una persona distinta de quien la preparó debe revisarla.",
        "Cauce no mueve dinero. Haz el pago en el canal del banco y registra el comprobante.",
    ]


def certificate_pdf(org, row, since, until):
    title = "Certificado de retenciones practicadas"
    text = (
        f"{org.legal_name or org.name}, NIT {org.nit or 'por confirmar'}, registró en sus libros retenciones practicadas a {row['name']}, NIT o cédula {row['nit']}, "
        f"por {cop(row['amount'])} entre el {since:%d/%m/%Y} y el {until:%d/%m/%Y}."
    )
    return title, [
        text,
        Spacer(1, 40),
        "Firma del agente retenedor: ______________________________",
        "Revisa concepto, base y norma antes de firmar. Este borrador no se ha enviado a nadie.",
    ]


DOCUMENTS = {
    "invoices": invoice_pdf,
    "claims": claim_pdf,
    "offers": offer_pdf,
    "lab-quotes": quote_pdf,
    "payslips": payslip_pdf,
    "payments": payment_pdf,
}


def label_pdf(samples):
    """Printable sample labels: code and point only, no customer data."""
    from reportlab.graphics.barcode import code128
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h, x0, y0 = 175, 78, 36, A4[1] - 36
    for i, s in enumerate(samples):
        k = i % 27
        if i and k == 0:
            c.showPage()
        x, y = x0 + (k % 3) * w, y0 - (k // 3 + 1) * h
        c.setFont("Helvetica-Bold", 11)
        c.drawString(x + 6, y + 58, s.code[:26])
        c.setFont("Helvetica", 8)
        c.drawString(x + 6, y + 46, s.point[:34])
        bar = code128.Code128(s.code, barHeight=26, barWidth=max(0.5, min(0.9, 150 / (11 * len(s.code) + 35))))
        bar.drawOn(c, x - 8, y + 12)
    c.save()
    return buf.getvalue()
