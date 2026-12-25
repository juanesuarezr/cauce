from core.api import _URLS as URLS
from core.api import (
    BASE,
    RESOURCES,
    Money,
    OrgView,
    Reason,
    Resource,
    by_model,
    command,
    find,
    lock_company,
    query,
    ref,
    register,
)
from core.errors import DomainError, Forbidden, NotFound, on_day
from core.models import CostCenter, audit
from core.permissions import can, require
from django.db import transaction
from django.http import HttpResponse
from django.urls import path
from rest_framework import serializers
from rest_framework.response import Response

from modules.finance import bank
from modules.finance.services import bill_from_document, submit_bill
from modules.lab.models import ServiceOrder
from modules.ledger.models import Account, Accrual
from modules.projects.models import Project

from . import importers, services
from .models import Arrival, AttachmentLink, Document, DocumentFile, ImportBatch, StoredFile


def _bill(doc):
    bill = getattr(doc, "bill", None)
    return {"id": str(bill.pk), "status": bill.status, "label": str(bill)} if bill else None


register(
    Resource(
        "documents",
        Document,
        "Documentos",
        "documento",
        read="document.read",
        write=None,
        section="inbox",
        fields="kind status issuer_nit issuer_name customer_nit number cufe issue_date due_date currency subtotal tax total "
        "description conflicts possible_duplicate_of suggested_project suggestion_reason step",
        filters="status kind",
        extra={"bill": _bill},
        help="Facturas y soportes que llegaron, con su original y la historia de cada copia.",
    )
)
register(
    Resource(
        "imports",
        ImportBatch,
        "Importaciones",
        "importación",
        read="document.read",
        fields="kind status needs summary options",
        filters="status kind",
        extra={"file": lambda b: b.file.name},
    )
)


def upload_of(request, field="file"):
    f = request.FILES.get(field)
    if f is None:
        raise DomainError("file_required", "Elige un archivo.", status=400, fields={field: "Elige un archivo."})
    return f.name, f.read()


class ImportDocument(OrgView):
    """Multipart upload. Repeating it is safe: the same content only adds a traceable arrival."""

    def post(self, request, org_id):
        require(self.ctx.membership, "document.import")
        files = request.FILES.getlist("file")
        if not files:
            raise DomainError("file_required", "Elige un archivo.", status=400)
        out = []
        for f in files[:20]:
            with transaction.atomic():
                lock_company(self.ctx.org)
                target = request.data.get("document")
                channel = request.data.get("channel", "archivo")[:20]
                doc, created = services.receive(
                    self.ctx.org, f.name, f.read(), channel, find("documents", self.ctx, target) if target else None
                )
                out.append(
                    {
                        "id": str(doc.pk),
                        "created": created,
                        "status": doc.status,
                        "label": str(doc),
                        "file": f.name,
                        "message": ""
                        if created
                        else f"Esta factura ya se registró el {on_day(doc.created_at)}. "
                        "Puedes comparar los dos archivos.",
                        "bill": _bill(doc),
                    }
                )
        return Response({"results": out})


class AttachView(OrgView):
    """Attach evidence to a record the person can already see."""

    def post(self, request, org_id, resource, pk):
        ctx = self.ctx
        if resource not in RESOURCES:
            raise NotFound()
        obj = find(resource, ctx, pk)
        res = RESOURCES[resource]
        if not (res.write and can(ctx.membership, res.write)) and not can(ctx.membership, "document.import"):
            raise Forbidden()
        name, content = upload_of(request)
        with transaction.atomic():
            link = services.attach(
                obj,
                services.store(ctx.org, name, content),
                request.data.get("purpose", "support")[:60],
                request.data.get("note", "")[:300],
            )
        return Response({"id": link.pk, "name": link.file.name, "purpose": link.purpose})

    def get(self, request, org_id, resource, pk):
        if resource not in RESOURCES:
            raise NotFound()
        obj = find(resource, self.ctx, pk)
        rows = services.attachments(obj).select_related("file", "by").order_by("at")
        return Response(
            {
                "results": [
                    {
                        "id": x.pk,
                        "file": x.file_id,
                        "name": x.file.name,
                        "purpose": x.purpose,
                        "note": x.note,
                        "by": str(x.by or ""),
                        "at": x.at,
                    }
                    for x in rows
                ]
            }
        )


SAFE_INLINE = {"application/pdf", "image/png", "image/jpeg"}


def visible_file(ctx, pk) -> StoredFile:
    """A file is readable only through some record this person may read."""
    file = StoredFile.objects.filter(org=ctx.org, pk=pk).first()
    if file is None:
        raise NotFound()
    if can(ctx.membership, "document.read"):
        docs = DocumentFile.objects.filter(file=file).exists() or Arrival.objects.filter(file=file).exists()
        if docs or ImportBatch.objects.filter(file=file).exists():
            return file
    for link in AttachmentLink.objects.filter(org=ctx.org, file=file):
        res = by_model(link.model)
        if (
            res
            and can(ctx.membership, res.read)
            and res.queryset(ctx.org, ctx.membership).filter(pk=link.object_id).exists()
        ):
            return file
    raise NotFound()


@query("files/<int:pk>", cap="task.read", summary="Descarga privada de un original")
def download(ctx, request, pk):
    file = visible_file(ctx, pk)
    audit("file.read", None, file=file.pk)
    inline = request.query_params.get("inline") and file.mime in SAFE_INLINE
    if request.query_params.get("text"):  # XML and tables are shown as inert text.
        text = services.read(file)[:200_000].decode("utf-8", errors="replace")
        return {"name": file.name, "text": text}
    out = HttpResponse(services.read(file), content_type=file.mime if inline else "application/octet-stream")
    safe = "".join(c if c.isalnum() or c in "._- " else "_" for c in file.name)
    out["Content-Disposition"] = f'{"inline" if inline else "attachment"}; filename="{safe}"'
    out["X-Content-Type-Options"] = "nosniff"
    out["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:"
    if inline and file.mime == "application/pdf":  # Browser PDF viewers do not run inside a sandboxed frame.
        out["Content-Security-Policy"] = (
            "default-src 'none'; object-src 'self'; plugin-types application/pdf; frame-ancestors 'self'"
        )
    return out


@query("documents/<uuid:pk>/evidence", cap="document.read", summary="Origen de cada dato")
def evidence(ctx, request, pk):
    doc = find("documents", ctx, pk)
    return {
        "files": [
            {"id": f.file_id, "name": f.file.name, "mime": f.file.mime, "source": f.source}
            for f in doc.files.select_related("file")
        ],
        "arrivals": [
            {
                "at": a.at.isoformat(),
                "channel": a.channel,
                "name": a.original_name,
                "repeated": a.repeated,
                "by": str(a.by or ""),
            }
            for a in doc.arrivals.select_related("by").order_by("at")
        ],
        "fields": [
            {
                "field": e.field,
                "value": e.value,
                "raw": e.raw,
                "transformation": e.transformation,
                "source": e.source,
                "locator": e.locator,
                "confidence": e.confidence,
                "author": e.author,
                "at": e.at.isoformat(),
                "file": e.file_id,
            }
            for e in doc.evidence.order_by("field", "id")
        ],
        "missing": services.missing_fields(doc),
    }


class ReviewIn(serializers.Serializer):
    issuer_nit = serializers.CharField(max_length=20, required=False)
    issuer_name = serializers.CharField(max_length=200, required=False)
    number = serializers.CharField(max_length=40, required=False)
    issue_date = serializers.DateField(required=False)
    due_date = serializers.DateField(required=False, allow_null=True)
    subtotal = Money(required=False, allow_null=True)
    tax = Money(required=False, allow_null=True)
    total = Money(required=False)
    description = serializers.CharField(max_length=300, required=False, allow_blank=True)
    project = ref(Project, False)
    order = ref(ServiceOrder, False)
    cost_center = ref(CostCenter, False)
    account = ref(Account, False)
    accrual = ref(Accrual, False)
    vat_deductible = serializers.BooleanField(default=False)
    withholding = Money(default=0)
    withholding_support = serializers.CharField(max_length=300, required=False, allow_blank=True)
    no_order_reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    reason = serializers.CharField(required=False, allow_blank=True)
    submit = serializers.BooleanField(default=False)


DOC_FIELDS = {
    "issuer_nit",
    "issuer_name",
    "number",
    "issue_date",
    "due_date",
    "subtotal",
    "tax",
    "total",
    "description",
}
BILL_FIELDS = {"vat_deductible", "withholding", "withholding_support", "no_order_reason", "accrual"}


@command(
    "documents/<uuid:pk>/review",
    cap="document.review",
    body=ReviewIn,
    on="documents",
    summary="Confirmar datos y crear el gasto",
)
def review(ctx, doc, data):
    services.correct(doc, {k: v for k, v in data.items() if k in DOC_FIELDS}, data.get("reason", ""))
    if doc.kind != "bill":
        doc.status = "registered"
        doc.save()
        return doc
    require(ctx.membership, "bill.write")
    bill = bill_from_document(
        doc,
        project=data.get("project"),
        order=data.get("order"),
        cost_center=data.get("cost_center"),
        account=data.get("account"),
        extra={k: v for k, v in data.items() if k in BILL_FIELDS and v is not None},
    )
    return submit_bill(bill) if data["submit"] else bill


@command(
    "documents/<uuid:pk>/not-duplicate",
    cap="document.review",
    body=Reason,
    on="documents",
    summary="Confirmar que son facturas distintas",
)
def not_duplicate(ctx, doc, data):
    if doc.status != "compare":
        raise DomainError("not_compare", "Este documento no está por comparar.")
    doc.status, doc.possible_duplicate_of = "conflict" if doc.conflicts else "review", None
    doc.save()
    return doc


@command(
    "documents/<uuid:pk>/discard",
    cap="document.review",
    body=Reason,
    on="documents",
    summary="Descartar conservando el original",
)
def discard(ctx, doc, data):
    if doc.status == "registered":
        raise DomainError("already_registered", "Este documento sustenta un gasto. Corrige el gasto.")
    doc.status, doc.semantic_key = "discarded", ""
    doc.save()
    return doc


# --- Tables --------------------------------------------------------------------------------------------------------
class ImportTable(OrgView):
    def post(self, request, org_id):
        kind = request.data.get("kind", "bank")
        require(self.ctx.membership, "bank.import" if kind == "bank" else importers.cap(kind))
        name, content = upload_of(request)
        options = {
            k: request.data[k]
            for k in ("bank_account", "opening", "closing", "delimiter", "sheet", "date_format", "number_format")
            if request.data.get(k)
        }
        with transaction.atomic():
            lock_company(self.ctx.org)
            file = services.store(self.ctx.org, name, content)
            batch = (
                ImportBatch.objects.filter(org=self.ctx.org, kind=kind, file=file).exclude(status="reverted").first()
            )
            if batch and batch.status == "committed":
                return Response(
                    {
                        "id": str(batch.pk),
                        "status": "committed",
                        "repeated": True,
                        "version": batch.version,
                        "message": "Este archivo ya se importó. No se repitió ningún registro.",
                    }
                )
            batch = batch or ImportBatch(org=self.ctx.org, kind=kind, file=file)
            batch.options = {**batch.options, **options}
            batch.save()
            batch = previewer(batch)
        return Response(RESOURCES["imports"].render(batch))


def previewer(batch):
    return bank.preview(batch) if batch.kind == "bank" else importers.preview(batch)


URLS += [
    path(f"{BASE}documents/import", ImportDocument.as_view()),
    path(f"{BASE}imports/upload", ImportTable.as_view()),
    path(f"{BASE}attachments/<str:resource>/<uuid:pk>", AttachView.as_view()),
]


@query("imports/<uuid:pk>/preview", cap="document.read", summary="Filas válidas, duplicadas y con error")
def import_preview(ctx, request, pk):
    batch = find("imports", ctx, pk)
    rows = batch.rows.all()[:500]
    return {
        "batch": RESOURCES["imports"].render(batch),
        "rows": [
            {"number": r.number, "state": r.state, "message": r.message, "data": r.data, "raw": r.raw} for r in rows
        ],
    }


class OptionsIn(serializers.Serializer):
    date_format = serializers.ChoiceField(["dmy", "mdy"], required=False)
    number_format = serializers.ChoiceField(["comma", "dot"], required=False)
    columns = serializers.DictField(child=serializers.IntegerField(min_value=0), required=False)
    bank_account = serializers.UUIDField(required=False)
    opening = Money(required=False, allow_null=True)
    closing = Money(required=False, allow_null=True)
    sheet = serializers.CharField(required=False)


@command(
    "imports/<uuid:pk>/options",
    cap="document.read",
    body=OptionsIn,
    on="imports",
    summary="Declarar formato y volver a revisar",
    financial=False,
)
def import_options(ctx, batch, data):
    require(ctx.membership, "bank.import" if batch.kind == "bank" else importers.cap(batch.kind))
    batch.options = {
        **batch.options,
        **{k: v if isinstance(v, dict) else str(v) for k, v in data.items() if v is not None},
    }
    return previewer(batch)


class CommitIn(serializers.Serializer):
    include = serializers.ListField(child=serializers.IntegerField(), default=list)


@command(
    "imports/<uuid:pk>/commit", cap="document.read", body=CommitIn, on="imports", summary="Importar las filas revisadas"
)
def import_commit(ctx, batch, data):
    if batch.kind == "bank":
        require(ctx.membership, "bank.import")
        return bank.commit(batch, set(data["include"]))
    require(ctx.membership, importers.cap(batch.kind))
    return importers.commit(batch)


@command(
    "imports/<uuid:pk>/revert",
    cap="document.read",
    body=Reason,
    on="imports",
    summary="Revertir un lote sin dependencias",
)
def import_revert(ctx, batch, data):
    require(ctx.membership, "bank.import" if batch.kind == "bank" else importers.cap(batch.kind))
    return bank.revert(batch, data["reason"]) if batch.kind == "bank" else importers.revert(batch, data["reason"])


@query("import-templates/<str:key>", cap="document.read", summary="Plantilla descargable")
def template(ctx, request, key):
    out = HttpResponse(importers.template(key), content_type="text/csv; charset=utf-8")
    out["Content-Disposition"] = f'attachment; filename="plantilla-{key}.csv"'
    return out
