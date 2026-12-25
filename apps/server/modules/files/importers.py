"""Opening data from templates: parties, projects, items, chart of accounts, balances, receivables, lab orders."""

from collections import Counter
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError
from core.models import CostCenter, SearchEntry, audit, normalize
from core.money import ZERO
from core.permissions import require

from modules.finance.models import Bill, Invoice, Party
from modules.inventory.models import Item
from modules.inventory.services import stock_in
from modules.lab.models import ServiceOrder
from modules.ledger.models import Account
from modules.ledger.services import Cr, Dr, post
from modules.projects.models import Project

from . import tabular
from .models import ImportRow
from .storage import read

T, D, M, Q = "text", "date", "money", "quantity"
SPECS = {
    "parties": (
        "party.write",
        [
            ("nit", T, 1),
            ("nombre", T, 1),
            ("cliente", T, 0),
            ("proveedor", T, 0),
            ("empleado", T, 0),
            ("municipio", T, 0),
            ("correo", T, 0),
        ],
    ),
    "projects": ("project.write", [("codigo", T, 1), ("nombre", T, 1), ("nit_cliente", T, 1), ("municipio", T, 0)]),
    "accounts": ("ledger.write", [("codigo", T, 1), ("nombre", T, 1), ("clase", T, 1), ("uso", T, 0)]),
    "opening": (
        "ledger.write",
        [("cuenta", T, 1), ("fecha", D, 1), ("debito", M, 0), ("credito", M, 0), ("nit", T, 0)],
    ),
    "receivables": (
        "invoice.post",
        [("numero", T, 1), ("nit", T, 1), ("fecha", D, 1), ("vencimiento", D, 1), ("saldo", M, 1)],
    ),
    "payables": (
        "bill.post",
        [("numero", T, 1), ("nit", T, 1), ("fecha", D, 1), ("vencimiento", D, 1), ("saldo", M, 1)],
    ),
    "stock": (
        "stock.write",
        [
            ("codigo", T, 1),
            ("nombre", T, 1),
            ("unidad", T, 1),
            ("lote", T, 1),
            ("cantidad", Q, 1),
            ("costo_unitario", M, 1),
        ],
    ),
    "lab_orders": ("lab.write", [("codigo_externo", T, 1), ("nit_cliente", T, 1), ("fecha", D, 1), ("estado", T, 0)]),
}
KINDS = {
    "activo": "asset",
    "pasivo": "liability",
    "patrimonio": "equity",
    "ingreso": "income",
    "gasto": "expense",
    "costo": "cost",
}


def spec(kind):
    if kind not in SPECS:
        raise DomainError("unknown_template", "No existe esa plantilla.", status=404)
    return SPECS[kind]


def cap(kind):
    return spec(kind)[0]


def template(kind) -> str:
    return "\ufeff" + ";".join(name for name, _, _ in spec(kind)[1]) + "\r\n"


def preview(batch):
    _, fields = spec(batch.kind)
    rows = tabular.table(read(batch.file), batch.file.mime, batch.options)
    if len(rows) < 2:
        raise DomainError("empty_file", "El archivo no trae filas.")
    header, body = rows[0], [r + [""] * (len(rows[0]) - len(r)) for r in rows[1:]]
    chosen = {k: int(v) for k, v in (batch.options.get("columns") or {}).items()}
    cols = chosen or {f: i for i, h in enumerate(header) for f, _, _ in fields if normalize(h).replace(" ", "_") == f}
    batch.rows.all().delete()
    if missing := [f for f, _, req in fields if req and f not in cols]:
        batch.status = "needs_format"
        batch.needs = [
            {"field": "columns", "question": "¿Qué trae cada columna?", "header": header, "missing": missing}
        ]
        batch.save()
        return batch
    dates = [r[cols[f]] for r in body for f, t, _ in fields if t == D and f in cols]
    amounts = [r[cols[f]] for r in body for f, t, _ in fields if t in (M, Q) and f in cols and r[cols[f]]]
    if needs := tabular.questions(dates, amounts, batch.options):
        batch.status, batch.needs = "needs_format", needs
        batch.save()
        return batch
    df = batch.options.get("date_format") or tabular.detect_date_format(dates)
    nf = batch.options.get("number_format") or tabular.detect_number_format(amounts)
    out, total, seen = [], ZERO, set()
    for n, raw in enumerate(body, 2):
        row, data, errors = ImportRow(batch=batch, number=n, raw=raw, state="valid"), {}, []
        for f, t, req in fields:
            v = raw[cols[f]].strip() if f in cols else ""
            if not v:
                if req:
                    errors.append(f"falta «{f}»")
                continue
            try:
                # Identifiers stay text, so leading zeros survive.
                data[f] = (
                    v if t == T else str(tabular.parse_date(v, df)) if t == D else str(tabular.parse_amount(v, nf))
                )
                if t == M:
                    total += Decimal(data[f])
            except ValueError as exc:
                errors.append(f"«{f}»: {exc}")
        if "nit" in data or "nit_cliente" in data:
            for k in ("nit", "nit_cliente"):
                if k in data:
                    data[k] = "".join(c for c in data[k].split("-")[0] if c.isdigit())
        key = tuple(data.get(f) for f, _, _ in fields[: 1 if batch.kind != "opening" else 5])
        if not errors and (key in seen or _exists(batch.org, batch.kind, data)):
            row.state, row.message = "duplicate", "Ya existe un registro con ese identificador."
        seen.add(key)
        if not errors and (why := _unknown(batch.org, batch.kind, data)):
            errors.append(why)
        if errors:
            row.state, row.message = "error", (f"Fila {n}: " + ", ".join(errors))[:300]
        row.data = data
        out.append(row)
    ImportRow.objects.bulk_create(out)
    tally = Counter(r.state for r in out)
    batch.status, batch.needs = "preview", []
    batch.summary = {
        "rows": len(out),
        "valid": tally["valid"],
        "duplicate": tally["duplicate"],
        "error": tally["error"],
        "total": f"{total:.2f}",
    }
    if batch.kind == "opening":
        d = sum((Decimal(r.data.get("debito", 0)) for r in out if r.state == "valid"), ZERO)
        c = sum((Decimal(r.data.get("credito", 0)) for r in out if r.state == "valid"), ZERO)
        batch.summary |= {"debit": f"{d:.2f}", "credit": f"{c:.2f}", "balanced": d == c}
    batch.save()
    return batch


def _exists(org, kind, d):
    return {
        "parties": lambda: Party.objects.filter(org=org, nit=d["nit"]),
        "projects": lambda: Project.objects.filter(org=org, code=d["codigo"]),
        "accounts": lambda: Account.objects.filter(org=org, code=d["codigo"]),
        "receivables": lambda: Invoice.objects.filter(org=org, number=d["numero"]),
        "payables": lambda: Bill.objects.filter(org=org, number=d["numero"], supplier__nit=d["nit"]),
        "lab_orders": lambda: ServiceOrder.objects.filter(org=org, external_id=d["codigo_externo"]),
    }.get(kind, lambda: Party.objects.none())().exists()


def _unknown(org, kind, d):
    nit = d.get("nit_cliente") or (d.get("nit") if kind != "parties" else None)
    if nit and not Party.objects.filter(org=org, nit=nit).exists():
        return f"el NIT {nit} no está en tus terceros"
    if kind == "opening" and not Account.objects.filter(org=org, code=d["cuenta"]).exists():
        return f"la cuenta {d['cuenta']} no está en el plan"
    if kind == "accounts" and normalize(d["clase"]) not in KINDS:
        return "la clase debe ser activo, pasivo, patrimonio, ingreso, gasto o costo"
    return ""


def commit(batch):
    if batch.status != "preview":
        raise Conflict("not_ready", "Este lote no está listo para importar.")
    if batch.summary["error"]:
        raise DomainError("rows_with_errors", "Hay filas con error. Corrígelas antes de importar.")
    if batch.summary.get("balanced") is False:
        raise DomainError("opening_unbalanced", "Los débitos y créditos de apertura no suman lo mismo.")
    require(current().membership, cap(batch.kind))
    org, rows = batch.org, list(batch.rows.filter(state="valid"))
    if not rows:
        raise Conflict("nothing_new", "Todas las filas ya existían. No se importó nada.")
    if batch.kind == "opening":
        _opening(batch, rows)
    else:
        for row in rows:
            obj = _create(org, batch.kind, row.data)
            row.state, row.model, row.object_id = "imported", obj._meta.label_lower, obj.pk
            row.save()
    batch.status = "committed"
    batch.save()
    return batch


def _opening(batch, rows):
    from datetime import date

    accounts = {a.code: a for a in Account.objects.filter(org=batch.org)}
    parties = {p.nit: p for p in Party.objects.filter(org=batch.org)}
    lines = []
    for r in rows:
        dims = {"party": parties.get(r.data.get("nit"))}
        if d := Decimal(r.data.get("debito", 0)):
            lines.append(Dr(accounts[r.data["cuenta"]], d, **dims))
        if c := Decimal(r.data.get("credito", 0)):
            lines.append(Cr(accounts[r.data["cuenta"]], c, **dims))
    entry = post(
        batch.org,
        date.fromisoformat(max(r.data["fecha"] for r in rows)),
        "Saldos de apertura",
        lines,
        source=batch,
        purpose="opening",
    )
    batch.rows.filter(state="valid").update(state="imported", model=entry._meta.label_lower, object_id=entry.pk)


def _create(org, kind, d):
    """Open receivables, payables and stock post against the opening account, so control accounts stay reconciled.

    Do not repeat those same totals inside the "opening" template: detectors compare both sides.
    """
    from datetime import date

    yes = lambda k: normalize(d.get(k, "")) in ("si", "x", "1", "yes")  # noqa: E731
    party = Party.objects.filter(org=org, nit=d.get("nit_cliente") or d.get("nit")).first()
    if kind == "parties":
        return Party.objects.create(
            org=org,
            nit=d["nit"],
            name=d["nombre"],
            is_customer=yes("cliente"),
            is_supplier=yes("proveedor"),
            is_employee=yes("empleado"),
            municipality=d.get("municipio", ""),
            email=d.get("correo", ""),
        )
    if kind == "projects":
        code = d["codigo"]
        center, _ = CostCenter.objects.get_or_create(org=org, code=code[:20], defaults={"name": d["nombre"][:120]})
        return Project.objects.create(
            org=org, code=code, name=d["nombre"], party=party, municipality=d.get("municipio", ""), cost_center=center
        )
    if kind == "accounts":
        use = d.get("uso", "")
        return Account.objects.create(
            org=org, code=d["codigo"], name=d["nombre"], kind=KINDS[normalize(d["clase"])], semantic=use
        )
    if kind == "receivables":
        value, day = Decimal(d["saldo"]), date.fromisoformat(d["fecha"])
        inv = Invoice.objects.create(
            org=org,
            party=party,
            number=d["numero"],
            date=day,
            due_date=date.fromisoformat(d["vencimiento"]),
            subtotal=value,
            total=value,
            prep_status="issued",
            fiscal_status="external",
            posted=True,
            vat_basis="Saldo de apertura",
        )
        post(
            org,
            day,
            f"Apertura factura {inv.number}",
            [Dr("customers", value, party=party), Cr("opening", value)],
            source=inv,
        )
        return inv
    if kind == "payables":
        value, day = Decimal(d["saldo"]), date.fromisoformat(d["fecha"])
        bill = Bill.objects.create(
            org=org,
            supplier=party,
            number=d["numero"],
            date=day,
            due_date=date.fromisoformat(d["vencimiento"]),
            subtotal=value,
            total=value,
            status="posted",
            support_type="other",
            support_reason="Saldo de apertura",
            description="Saldo de apertura",
        )
        post(
            org,
            day,
            f"Apertura factura {bill.number}",
            [Dr("opening", value), Cr("suppliers", value, party=party)],
            source=bill,
        )
        return bill
    if kind == "stock":
        item, _ = Item.objects.get_or_create(
            org=org, code=d["codigo"], defaults={"name": d["nombre"], "unit": d["unidad"]}
        )
        lot = stock_in(
            org, item=item, lot=d["lote"], quantity=Decimal(d["cantidad"]), unit_cost=Decimal(d["costo_unitario"])
        )
        value = Decimal(d["cantidad"]) * Decimal(d["costo_unitario"])
        if value:
            post(org, lot.updated_at.date(), f"Apertura de {item}", [Dr("accruals", value), Cr("opening", value)])
        return lot
    status = {"en campo": "field", "en laboratorio": "lab", "con informe": "reported"}.get(
        normalize(d.get("estado", "")), "open"
    )
    return ServiceOrder.objects.create(
        org=org,
        number=f"EXT-{d['codigo_externo']}"[:30],
        external_id=d["codigo_externo"],
        kind="external",
        party=party,
        date=date.fromisoformat(d["fecha"]),
        status=status,
    )


REVERTIBLE = {"parties", "projects", "accounts", "lab_orders"}


def revert(batch, reason):
    from django.db.models import ProtectedError

    if batch.status != "committed":
        raise Conflict("not_committed", "Solo se revierten importaciones confirmadas.")
    if batch.kind not in REVERTIBLE:
        raise Conflict(
            "needs_reversal",
            "Este lote ya movió los libros. Se corrige con un reverso contable, no borrándolo.",
            next_action="Abre Libros y reversa los asientos de apertura.",
        )
    model = {"parties": Party, "projects": Project, "accounts": Account, "lab_orders": ServiceOrder}[batch.kind]
    ids = list(batch.rows.filter(state="imported").values_list("object_id", flat=True))
    blockers = []
    for rel in model._meta.related_objects:
        if rel.one_to_many or rel.one_to_one:
            field = rel.field.name
            used = rel.related_model.objects.filter(**{f"{field}__in": ids})
            if used.exists():
                blockers.append(f"{used.count()} en {rel.related_model._meta.verbose_name}")
    if blockers:
        raise Conflict("import_in_use", "Hay registros que ya usan estos datos: " + ", ".join(blockers) + ".")
    try:
        model.objects.filter(pk__in=ids).delete()
    except ProtectedError as exc:
        raise Conflict("import_in_use", "Hay registros que ya usan estos datos.") from exc
    SearchEntry.objects.filter(object_id__in=ids).delete()
    batch.status = "reverted"
    batch.save()
    audit("import.revert", batch, reason=reason, rows=len(ids))
    return batch
