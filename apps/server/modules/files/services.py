import re
from datetime import date
from decimal import Decimal

from core.context import current
from core.errors import Conflict, DomainError, on_day
from core.jobs import emit
from core.models import audit
from django.db.models import Count

from .extract import MONEY, from_text, from_xml, ocr_text, pdf_text
from .models import Arrival, AttachmentLink, Document, DocumentFile, FieldEvidence, StoredFile
from .storage import invalid, read, store, unzip

SCALARS = [
    "issuer_nit",
    "issuer_name",
    "customer_nit",
    "number",
    "cufe",
    "issue_date",
    "due_date",
    "currency",
    "subtotal",
    "tax",
    "total",
    "description",
]
CRITICAL = ["issuer_nit", "issue_date", "currency", "tax", "total"]
PRIORITY = {"structured": 0, "high": 1, "low": 2}


def nit_base(nit: str) -> str:
    """NIT without check digit: '900.123.456-7' and '900123456' identify the same party."""
    head = nit.split("-")[0]
    return re.sub(r"\D", "", head)


def semantic_key(kind, nit, number, cufe="") -> str:
    clean = re.sub(r"[^A-Z0-9]", "", (number or "").upper())
    return f"{kind}:{nit_base(nit)}:{clean}" if nit and clean else ""


def extract(file: StoredFile, content: bytes):
    if file.mime == "application/xml":
        kind, found = from_xml(content)
        return kind, "ack" if kind == "ack" else "xml", found
    if file.mime == "application/pdf":
        return None, "pdf", from_text(pdf_text(content))
    if file.mime.startswith("image/"):
        text = ocr_text(content, ".jpg" if file.mime.endswith("jpeg") else ".png")
        return None, "image", from_text(text, "low") if text else []
    raise invalid(
        "Este archivo no es una factura.", "Si es un extracto bancario o una tabla, súbelo desde «Subir extracto»."
    )


def typed(field, value):
    if value in ("", None):
        return None
    if field in MONEY:
        return Decimal(value)
    return date.fromisoformat(value) if field.endswith("_date") else value


def receive(org, name: str, content: bytes, channel="archivo", attach_to: Document | None = None):
    """One upload is one traceable arrival. It joins an existing record or opens a new one."""
    user = current().user
    upload = store(org, name, content)
    parts = [(upload, content)]
    if upload.mime == "application/zip":
        parts = [(store(org, n, c), c) for n, c in unzip(content)]
        if not parts:
            raise invalid("El ZIP está vacío.")

    known = DocumentFile.objects.filter(document__org=org, file__in=[f for f, _ in parts]).select_related("document")
    exact = known.first()
    results = []
    for file, data in parts:
        kind, source, found = extract(file, data)
        results.append((file, kind, source, found))
    results.sort(key=lambda r: {"xml": 0, "pdf": 1}.get(r[2], 2))
    best = {}
    for _, _, _, found in results:
        for item in sorted(found, key=lambda f: PRIORITY[f.confidence]):
            if item.value:
                best.setdefault(item.field, item.value)
    kind = next((k for _, k, _, _ in results if k and k != "ack"), "bill")
    # The company's own NIT on the supplier side means this is a sales invoice made elsewhere.
    if kind == "bill" and org.nit and nit_base(best.get("issuer_nit", "")) == nit_base(org.nit):
        kind = "invoice"
    key = semantic_key(kind, best.get("issuer_nit", ""), best.get("number", ""))
    document = attach_to or (exact.document if exact else None)
    if document is None and best.get("cufe"):
        document = Document.objects.filter(org=org, cufe=best["cufe"]).first()
    if document is None and key:
        document = Document.objects.filter(org=org, semantic_key=key).first()

    created = document is None
    if created:
        document = Document(org=org, kind=kind, semantic_key=key)
        for field in SCALARS:
            if best.get(field):
                setattr(document, field, typed(field, best[field]))
        rival = _lookalike(org, document)
        if rival:
            document.status, document.possible_duplicate_of = "compare", rival
        _suggest(document)
        document.save()
    for file, _, source, found in results:
        _, new = DocumentFile.objects.get_or_create(document=document, file=file, defaults={"source": source})
        if new:
            FieldEvidence.objects.bulk_create(
                FieldEvidence(
                    document=document,
                    file=file,
                    source=source,
                    field=f.field,
                    value=f.value,
                    raw=f.raw,
                    locator=f.locator,
                    confidence=f.confidence,
                    transformation=f.transformation,
                )
                for f in found
            )
    Arrival.objects.create(
        document=document, file=upload, channel=channel, original_name=name[:200], repeated=not created, by=user
    )
    _check_conflicts(document, fill=not created)
    if created:
        emit("document.received", document)
    audit("document.arrival", document, channel=channel, repeated=not created)
    return document, created


def _lookalike(org, doc):
    """Same number and value from an apparently different issuer: ask, never decide."""
    if not doc.number or doc.total is None:
        return None
    same = Document.objects.filter(org=org, kind=doc.kind, number=doc.number, total=doc.total)
    return same.exclude(status="discarded").first()


def _suggest(doc):
    from modules.finance.models import Bill

    if not doc.issuer_nit:
        return
    past = Bill.objects.filter(org=doc.org, supplier__nit=nit_base(doc.issuer_nit), project__isnull=False)
    top = past.values("project").annotate(n=Count("id")).order_by("-n", "project").first()
    if top:
        doc.suggested_project_id = top["project"]
        doc.suggestion_reason = (
            f"Usaste este proyecto con este proveedor {'1 vez' if top['n'] == 1 else str(top['n']) + ' veces'}."
        )


def _check_conflicts(doc, fill=False):
    """Compare what each file says. Disagreement on a critical field stops approval."""
    from modules.finance.models import Bill

    by_field = {}
    for ev in doc.evidence.exclude(confidence__in=["low", "person"]).exclude(value=""):
        value = nit_base(ev.value) if ev.field == "issuer_nit" else ev.value
        if ev.field in MONEY:
            value = str(Decimal(value).quantize(Decimal("0.01")))
        by_field.setdefault(ev.field, {}).setdefault(value, []).append(ev)
    posted = Bill.objects.filter(document=doc).exclude(status="draft").exists()
    changed = False
    if fill and not posted:
        for field in SCALARS:
            if getattr(doc, field) in (None, "") and field in by_field:
                setattr(doc, field, typed(field, next(iter(by_field[field].values()))[0].value))
                changed = True
    conflicts = [
        {"field": f, "options": [{"value": v, "sources": sorted({e.source for e in evs})} for v, evs in values.items()]}
        for f, values in by_field.items()
        if f in CRITICAL and len(values) > 1
    ]
    if conflicts != doc.conflicts:
        doc.conflicts, changed = conflicts, True
        if conflicts and doc.status == "review":
            doc.status = "conflict"
        if conflicts and posted:
            emit("document.conflict_after_posting", doc)
    if changed:
        doc.save()


REQUIRED = ["issuer_nit", "issuer_name", "number", "issue_date", "total"]


def correct(doc: Document, values: dict, reason: str):
    """Apply a person's corrections, keeping every original reading and who changed it."""
    if doc.status in ("registered", "discarded"):
        raise Conflict("locked_record", "Este documento ya se registró. Corrige el gasto, no el soporte.")
    user = current().user
    for field, value in values.items():
        old = getattr(doc, field)
        if value == old:
            continue
        FieldEvidence.objects.create(
            document=doc,
            field=field,
            value="" if value is None else str(value),
            raw="" if old is None else str(old),
            source="person",
            confidence="person",
            author=str(user or ""),
            transformation="Corrección manual",
        )
        setattr(doc, field, value)
    if doc.conflicts:
        decided = {e.field for e in doc.evidence.filter(confidence="person")} | set(values)
        pending = [c["field"] for c in doc.conflicts if c["field"] not in decided]
        if pending or not reason:
            raise DomainError(
                "conflict_unresolved",
                "Los soportes no coinciden. Elige el valor correcto de cada campo y explica por qué.",
                fields={f: "Elige cuál valor es el correcto." for f in pending} or {"reason": "Explica tu decisión."},
            )
        doc.conflicts = []
    if doc.status == "conflict" and not doc.conflicts:
        doc.status = "review"
    key = semantic_key(doc.kind, doc.issuer_nit, doc.number)
    twin = Document.objects.filter(org=doc.org, semantic_key=key).exclude(pk=doc.pk).first() if key else None
    if twin:
        raise Conflict(
            "duplicate_document",
            f"Esta factura ya se registró el {on_day(twin.created_at)}. Puedes comparar los dos archivos.",
            next_action="Comparar facturas",
            existing={"resource": "documents", "id": str(twin.pk)},
        )
    doc.semantic_key = key
    doc.save()


def missing_fields(doc):
    out = {f: "Completa este dato." for f in REQUIRED if getattr(doc, f) in (None, "")}
    if doc.total is not None and doc.subtotal is not None and doc.subtotal + (doc.tax or 0) != doc.total:
        out["total"] = "El valor antes de impuestos más el IVA no suma el total. Revisa los tres valores."
    return out


def attach(obj, file: StoredFile, purpose: str, note=""):
    link = AttachmentLink.objects.create(
        org=obj.org,
        file=file,
        model=obj._meta.label_lower,
        object_id=obj.pk,
        purpose=purpose,
        note=note,
        by=current().user,
    )
    audit("attachment.add", obj, purpose=purpose, file=file.name)
    return link


def attachments(obj):
    return AttachmentLink.objects.filter(org=obj.org, model=obj._meta.label_lower, object_id=obj.pk)


def has_support(obj, purpose=None):
    qs = attachments(obj)
    return (qs.filter(purpose=purpose) if purpose else qs).exists()


__all__ = ["attach", "attachments", "correct", "has_support", "missing_fields", "read", "receive", "store"]
