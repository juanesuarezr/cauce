"""Statements: import without duplicates, propose matches with reasons, classify own movements."""

import hashlib
from collections import Counter
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import emit
from core.models import audit, normalize
from core.money import ZERO, cop
from django.db.models import F, Q, Sum

from modules.files import tabular
from modules.files.models import ImportBatch, ImportRow
from modules.files.storage import read
from modules.ledger.models import Account
from modules.ledger.services import Cr, Dr, account, post, require_open, reverse

from .models import BankAccount, BankLine, Invoice, LoanInstallment, PaymentIntent, Settlement, Statement

ALIASES = {
    "date": {"fecha", "date", "fecha movimiento", "fecha operacion"},
    "description": {"descripcion", "concepto", "detalle", "description", "transaccion"},
    "reference": {"referencia", "reference", "documento", "ref"},
    "bank_id": {"id", "identificador", "id transaccion", "numero transaccion", "fitid"},
    "amount": {"valor", "monto", "importe", "amount"},
    "debit": {"debito", "debitos", "retiros", "cargos", "salidas"},
    "credit": {"credito", "creditos", "depositos", "abonos", "entradas"},
}


def ensure_ledger_account(bank: BankAccount, created=False):
    if bank.ledger_account_id:
        return
    parent = account(bank.org, "loans" if bank.kind == "card" else "bank")
    n = Account.objects.filter(org=bank.org, code__startswith=parent.code).count()
    BankAccount.objects.filter(pk=bank.pk).update(
        ledger_account=Account.objects.create(
            org=bank.org, code=f"{parent.code}{n:02d}", name=bank.name, kind=parent.kind
        )
    )
    bank.refresh_from_db()


def columns(header: list[str], chosen: dict) -> dict[str, int]:
    out = {k: int(v) for k, v in (chosen or {}).items() if str(v).isdigit() and int(v) < len(header)}
    if not out:
        for i, name in enumerate(header):
            for field, names in ALIASES.items():
                if normalize(name) in names:
                    out.setdefault(field, i)
    return out


def preview(batch: ImportBatch):
    """(Re)build the rows of a statement import from its file and declared options."""
    if batch.status == "committed":
        raise Conflict("already_imported", "Este extracto ya se importó. No se repitió ningún movimiento.")
    bank = BankAccount.objects.filter(org=batch.org, pk=batch.options.get("bank_account")).first()
    if bank is None:
        raise DomainError(
            "bank_required", "Elige a qué cuenta pertenece el extracto.", fields={"bank_account": "Elige la cuenta."}
        )
    rows = tabular.table(read(batch.file), batch.file.mime, batch.options)
    if len(rows) < 2:
        raise DomainError("empty_file", "El archivo no trae movimientos.")
    header, body = rows[0], [r + [""] * (len(rows[0]) - len(r)) for r in rows[1:]]
    cols = columns(header, batch.options.get("columns"))
    batch.rows.all().delete()
    if "date" not in cols or not ({"amount"} <= cols.keys() or {"debit", "credit"} & cols.keys()):
        batch.status, batch.needs = (
            "needs_format",
            [{"field": "columns", "question": "¿Qué trae cada columna?", "header": header, "sample": body[0]}],
        )
        batch.save()
        return batch
    dates = [r[cols["date"]] for r in body]
    amounts = [r[cols[c]] for r in body for c in ("amount", "debit", "credit") if c in cols and r[cols[c]]]
    batch.needs = tabular.questions(dates, amounts, batch.options)
    if batch.needs:
        batch.status, batch.summary = "needs_format", {"header": header, "sample": body[0]}
        batch.save()
        return batch
    date_fmt = batch.options.get("date_format") or tabular.detect_date_format(dates)
    num_fmt = batch.options.get("number_format") or tabular.detect_number_format(amounts)
    known_ids = set(BankLine.objects.filter(bank_account=bank).exclude(bank_id="").values_list("bank_id", flat=True))
    known_prints = set(BankLine.objects.filter(bank_account=bank, bank_id="").values_list("fingerprint", flat=True))
    counts, out, total, seen_ids = Counter(), [], ZERO, set()
    for number, raw in enumerate(body, 2):
        row = ImportRow(batch=batch, number=number, raw=raw, state="valid")
        get = lambda c, raw=raw: raw[cols[c]] if c in cols else ""  # noqa: E731
        try:
            day = tabular.parse_date(get("date"), date_fmt)
            if "amount" in cols:
                value = tabular.parse_amount(get("amount"), num_fmt)
            else:
                value = tabular.parse_amount(get("credit") or "0", num_fmt) - abs(
                    tabular.parse_amount(get("debit") or "0", num_fmt)
                )
            if value == 0:
                raise ValueError("el movimiento no tiene valor")
        except ValueError as exc:
            row.state, row.message = "error", f"Fila {number}: {exc}."
            out.append(row)
            continue
        base = f"{day}|{value:.2f}|{normalize(get('description'))}|{normalize(get('reference'))}"
        counts[base] += 1  # Identical legitimate movements in one file stay distinct by position.
        fingerprint = hashlib.sha256(f"{base}|{counts[base]}".encode()).hexdigest()
        row.data = {
            "date": day.isoformat(),
            "amount": f"{value:.2f}",
            "description": get("description")[:300],
            "reference": get("reference")[:120],
            "bank_id": get("bank_id")[:120],
            "fingerprint": fingerprint,
        }
        total += value
        if row.data["bank_id"]:
            if row.data["bank_id"] in known_ids or row.data["bank_id"] in seen_ids:
                row.state, row.message = "duplicate", "Este movimiento ya está registrado con el mismo identificador."
            seen_ids.add(row.data["bank_id"])
        elif fingerprint in known_prints:
            row.state = "duplicate"
            row.message = "Se parece a un movimiento ya importado. Inclúyelo solo si el banco lo repitió de verdad."
        out.append(row)
    ImportRow.objects.bulk_create(out)
    tally = Counter(r.state for r in out)
    opening, closing = (batch.options.get(k) for k in ("opening", "closing"))
    summary = {
        "rows": len(out),
        "valid": tally["valid"],
        "duplicate": tally["duplicate"],
        "error": tally["error"],
        "total": f"{total:.2f}",
        "columns": cols,
    }
    if opening not in (None, "") and closing not in (None, ""):
        gap = Decimal(opening) + total - Decimal(closing)
        summary |= {"balance_gap": f"{gap:.2f}", "balanced": gap == 0}
    batch.status, batch.summary = "preview", summary
    batch.save()
    return batch


def commit(batch: ImportBatch, include: set[int]):
    if batch.status != "preview":
        raise Conflict(
            "not_ready", "Este lote no está listo para importar.", next_action="Revisa el formato del archivo."
        )
    if batch.summary.get("error"):
        raise DomainError("rows_with_errors", "Hay filas con error. Corrige el archivo o el formato antes de importar.")
    if batch.summary.get("balanced") is False:
        raise DomainError(
            "statement_unbalanced",
            f"El extracto no cuadra: faltan {cop(batch.summary['balance_gap'])} por explicar entre los saldos.",
            next_action="Revisa el saldo inicial, el final o si faltan movimientos.",
        )
    bank = BankAccount.objects.get(org=batch.org, pk=batch.options["bank_account"])
    rows = list(batch.rows.all())
    days = [r.data["date"] for r in rows]
    from datetime import date

    statement = Statement.objects.create(
        org=batch.org,
        bank_account=bank,
        batch=batch,
        start=date.fromisoformat(min(days)),
        end=date.fromisoformat(max(days)),
        opening=batch.options.get("opening") or None,
        closing=batch.options.get("closing") or None,
    )
    for row in rows:
        if row.state != "valid" and not (row.number in include and not row.data["bank_id"]):
            continue
        d = row.data
        if row.state == "duplicate":
            d["fingerprint"] = hashlib.sha256((d["fingerprint"] + str(batch.pk)).encode()).hexdigest()
        line = BankLine.objects.create(
            org=batch.org,
            bank_account=bank,
            statement=statement,
            date=date.fromisoformat(d["date"]),
            description=d["description"],
            reference=d["reference"],
            bank_id=d["bank_id"],
            fingerprint=d["fingerprint"],
            amount=Decimal(d["amount"]),
        )
        row.state, row.model, row.object_id = "imported", line._meta.label_lower, line.pk
        row.save()
    batch.status = "committed"
    batch.save()
    emit("statement.imported", statement)
    return statement


def revert(batch: ImportBatch, reason: str):
    if batch.status != "committed":
        raise Conflict("not_committed", "Solo se revierten importaciones confirmadas.")
    lines = BankLine.objects.filter(statement__batch=batch)
    used = lines.filter(applied__gt=0)
    if used.exists():
        raise Conflict(
            "import_in_use",
            f"{used.count()} movimientos ya están conciliados. Deshaz esos cruces primero.",
            existing=[{"resource": "bank-lines", "id": str(x.pk), "label": str(x)} for x in used[:20]],
        )
    ids = list(lines.values_list("pk", flat=True))
    lines.delete()
    Statement.objects.filter(batch=batch).delete()
    from core.models import SearchEntry

    SearchEntry.objects.filter(object_id__in=ids).delete()
    batch.status = "reverted"
    batch.save()
    audit("import.revert", batch, reason=reason, rows=len(ids))
    return batch


def consume(line: BankLine, amount: Decimal, classification=""):
    """Reserve part of a bank movement. One peso is explained once."""
    if amount <= 0 or amount > line.remaining:
        raise Conflict(
            "bank_line_exceeded",
            f"De este movimiento solo quedan {cop(line.remaining)} por aclarar.",
            existing={"resource": "bank-lines", "id": str(line.pk)},
        )
    line.applied += amount
    line.status = "matched" if line.remaining == 0 else "partial"
    line.classification = classification or line.classification
    line.save()


def release(line: BankLine, amount: Decimal):
    line.applied -= amount
    line.status = "open" if line.applied == 0 else "partial"
    if line.applied == 0:
        line.classification = ""
    line.save()


def candidates(line: BankLine) -> list[dict]:
    """Ranked options with the reason for each. Two equal options never resolve themselves."""
    out = []
    if line.status == "matched":
        return out
    text = normalize(f"{line.description} {line.reference}")
    left = line.remaining
    if line.amount > 0:
        rows = Invoice.objects.filter(org=line.org, posted=True, settled__lt=F("total")).select_related("party")
        for inv in rows.prefetch_related("deductions"):
            why = []
            if inv.expected_cash == left:
                why.append("El valor es igual a lo que esperabas recibir")
            elif inv.balance == left:
                why.append("El valor es igual al saldo de la factura")
            named = bool(inv.number and normalize(inv.number) in text)
            if named:
                why.append("El banco menciona el número de la factura")
            known = inv.party.nit in text or normalize(inv.party.name)[:12] in text
            if known:
                why.append("El banco menciona al cliente")
            partial = inv.expected_cash > left and (named or known)
            if partial:
                why.append(f"Sería un abono parcial. Esperabas {cop(inv.expected_cash)}")
            if why:
                out.append(
                    {
                        "kind": "invoice",
                        "id": inv.pk,
                        "version": inv.version,
                        "label": str(inv),
                        "date": inv.date,
                        "expected": inv.expected_cash,
                        "balance": inv.balance,
                        "reasons": why,
                        "exact": inv.expected_cash == left,
                        "named": named,
                        "score": 4 * named + 3 * (inv.expected_cash == left) + 2 * known + (inv.balance == left),
                    }
                )
    else:
        for p in PaymentIntent.objects.filter(
            org=line.org, status__in=["sent", "unknown", "confirmed"], bank_account=line.bank_account, amount=left
        ).select_related("party"):
            out.append(
                {
                    "kind": "payment",
                    "id": p.pk,
                    "version": p.version,
                    "label": str(p),
                    "date": p.executed_at,
                    "expected": p.amount,
                    "balance": p.amount,
                    "reasons": ["Es un pago preparado por el mismo valor"],
                    "exact": True,
                    "named": p.number.lower() in text,
                    "score": 4,
                }
            )
        for q in LoanInstallment.objects.filter(org=line.org, paid=False).select_related("loan"):
            if q.total == left:
                out.append(
                    {
                        "kind": "installment",
                        "id": q.pk,
                        "version": q.version,
                        "label": str(q),
                        "date": q.due_date,
                        "expected": q.total,
                        "balance": q.total,
                        "reasons": ["Es una cuota por el mismo valor"],
                        "exact": True,
                        "named": False,
                        "score": 3,
                    }
                )
    twins = BankLine.objects.filter(org=line.org, amount=-line.amount, applied=0).exclude(
        bank_account=line.bank_account
    )
    for t in twins:
        if abs((t.date - line.date).days) <= 3:
            out.append(
                {
                    "kind": "transfer",
                    "id": t.pk,
                    "version": t.version,
                    "label": str(t),
                    "date": t.date,
                    "expected": left,
                    "balance": left,
                    "named": False,
                    "exact": True,
                    "score": 3,
                    "reasons": [f"Salió y entró el mismo valor entre tus cuentas ({t.bank_account})"],
                }
            )
    out.sort(key=lambda c: (-c["score"], str(c["date"]), str(c["id"])))
    return out


def unambiguous(options: list[dict]) -> dict | None:
    exact = [o for o in options if o["exact"]]
    return exact[0] if len(exact) == 1 and exact[0]["named"] else None


def transfer(out_line: BankLine, in_line: BankLine):
    if out_line.amount > 0:
        out_line, in_line = in_line, out_line
    if out_line.amount != -in_line.amount or out_line.bank_account_id == in_line.bank_account_id:
        raise DomainError("not_a_transfer", "Un traslado sale de una cuenta y entra a otra por el mismo valor.")
    if out_line.applied or in_line.applied:
        raise Conflict("bank_line_used", "Uno de los movimientos ya está conciliado.")
    value = in_line.amount
    entry = post(
        in_line.org,
        in_line.date,
        f"Traslado entre cuentas propias: {out_line.bank_account} a {in_line.bank_account}",
        [Dr(in_line.bank_account.ledger_account, value), Cr(out_line.bank_account.ledger_account, value)],
        source=out_line,
        purpose=f"transfer-{out_line.version}",
    )
    consume(out_line, value, "transfer")
    consume(in_line, value, "transfer")
    return entry


CLASSES = {
    "fee": ("Comisión bancaria", "bank_fees", -1),
    "gmf": ("Gravamen a movimientos financieros", "bank_fees", -1),
    "interest_paid": ("Intereses", "interest_expense", -1),
    "interest_income": ("Rendimientos", "interest_income", 1),
    "transit": ("Traslado propio pendiente de la otra cuenta", "bank_transit", 0),
    "unidentified": ("Consignación por identificar", "unidentified_deposits", 1),
    "tax": ("Pago de impuestos", "taxes_payable", -1),
    "contributions": ("Pago de aportes de nómina", "payroll_contributions", -1),
    "capital": ("Aporte de socios", "capital", 1),
    "refund": ("Devolución de un proveedor", "other_income", 1),
}


def classify(line: BankLine, kind: str, note=""):
    label, semantic, sign = CLASSES[kind]
    if sign and (line.amount > 0) != (sign > 0):
        raise DomainError("wrong_direction", f"«{label}» no corresponde con el sentido de este movimiento.")
    value, own = line.remaining, line.bank_account.ledger_account
    lines = [Dr(own, value), Cr(semantic, value)] if line.amount > 0 else [Dr(semantic, value), Cr(own, value)]
    entry = post(
        line.org,
        line.date,
        f"{label}: {line.description} {note}".strip(),
        lines,
        source=line,
        purpose=f"classify-{line.version}",
    )
    consume(line, value, kind)
    return entry


def undo_line(line: BankLine, reason: str):
    """Undo a classification, transfer or settlement; the statement stays as the bank sent it."""
    from modules.ledger.models import JournalEntry

    from .services import undo_settlement

    settlements = Settlement.objects.filter(lines__bank_line=line, status="confirmed").distinct()
    if settlements:
        for s in settlements:
            undo_settlement(s, reason)
        return BankLine.objects.get(pk=line.pk)
    entries = JournalEntry.objects.filter(org=line.org, source_model=line._meta.label_lower, reversed_by=None)
    entry = entries.filter(source_id=line.pk).order_by("-created_at").first()
    peer = None
    if line.classification == "transfer":
        for t in BankLine.objects.filter(org=line.org, classification="transfer", amount=-line.amount):
            e = entries.filter(source_id=t.pk).first()
            if e and not entry and e.lines.filter(account=line.bank_account.ledger_account).exists():
                entry, peer = e, t
                break
            if entry and entry.lines.filter(account=t.bank_account.ledger_account).exists():
                peer = t
                break
    if entry is None:
        raise Conflict("nothing_to_undo", "Este movimiento no tiene un cruce para deshacer.")
    require_open(line.org, line.date)
    reverse(entry, line.date, reason)
    release(line, line.applied)
    if peer:
        release(peer, peer.applied)
    audit("bank.undo", line, reason=reason)
    return line


def reconciliation(bank: BankAccount, until) -> dict:
    """Books versus statement for one account at a date, with every open item."""
    from modules.ledger.models import JournalLine

    side = JournalLine.objects.filter(org=bank.org, account=bank.ledger_account, date__lte=until)
    t = side.aggregate(d=Sum("debit"), c=Sum("credit"))
    books = (t["d"] or ZERO) - (t["c"] or ZERO)
    last = Statement.objects.filter(bank_account=bank, end__lte=until, closing__isnull=False).order_by("-end").first()
    lines = BankLine.objects.filter(bank_account=bank, date__lte=until).filter(~Q(status="matched"))
    pending = sum(((1 if x.amount > 0 else -1) * x.remaining for x in lines), ZERO)
    waiting = PaymentIntent.objects.filter(org=bank.org, bank_account=bank, status="confirmed", executed_at__lte=until)
    unseen = waiting.aggregate(s=Sum("amount"))["s"] or ZERO
    statement = last.closing if last else None
    return {
        "bank_account": bank.pk,
        "label": str(bank),
        "until": until,
        "books": books,
        "statement": statement,
        "statement_date": last.end if last else None,
        "unexplained": pending,
        "payments_not_in_bank": unseen,
        "difference": None if statement is None else statement - (books + pending + unseen),
        "open_lines": lines.count(),
    }


__all__ = ["candidates", "classify", "commit", "current", "preview", "revert", "transfer", "undo_line"]
