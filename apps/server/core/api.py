"""Two building blocks for the HTTP layer: resources (list, read, draft edits) and commands (state changes).

Business rules live in the modules' services; nothing here knows about invoices or samples.
"""

import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from django.db import connection, transaction
from django.db.models import Q
from django.urls import path as url
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from .context import current
from .errors import Conflict, DomainError, Forbidden, NotFound
from .models import IdempotencyKey, Membership, Organization, OrgModel, SearchEntry, User, audit, normalize
from .money import MoneyField, ScaledDecimalField
from .permissions import can, require

BASE = "organizations/<uuid:org_id>/"


class ExactDecimal(serializers.DecimalField):
    """Decimal string without trailing zeros, for quantities and rates."""

    def to_internal_value(self, data):
        if isinstance(data, float):
            raise serializers.ValidationError("Envía el número como texto para conservarlo exacto.")
        return super().to_internal_value(data)

    def to_representation(self, value):
        return format(value.normalize(), "f")


class Money(ExactDecimal):
    def __init__(self, **kwargs):
        super().__init__(max_digits=18, decimal_places=2, **kwargs)

    def to_representation(self, value):
        return f"{value:.2f}"


class OrgRelated(serializers.PrimaryKeyRelatedField):
    def get_queryset(self):
        return super().get_queryset().filter(org=current().org)


class Colleague(serializers.PrimaryKeyRelatedField):
    """A person of the current company: naming a stranger by number would reveal who else uses the server."""

    def get_queryset(self):
        return super().get_queryset().filter(pk__in=current().org.memberships.values("user"))


class OrgSerializer(serializers.ModelSerializer):
    serializer_related_field = OrgRelated

    def build_standard_field(self, field_name, model_field):
        if isinstance(model_field, ScaledDecimalField):
            kwargs = {"required": not (model_field.null or model_field.has_default()), "allow_null": model_field.null}
            if isinstance(model_field, MoneyField):
                return Money, kwargs
            return ExactDecimal, {**kwargs, "max_digits": 18, "decimal_places": model_field.places}
        return super().build_standard_field(field_name, model_field)

    def build_relational_field(self, field_name, relation_info):
        cls, kwargs = super().build_relational_field(field_name, relation_info)
        if relation_info.related_model is User:
            cls = Colleague
        elif not issubclass(relation_info.related_model, OrgModel):
            cls = serializers.PrimaryKeyRelatedField
        return cls, kwargs

    def to_representation(self, instance):
        out = super().to_representation(instance)
        for f in instance._meta.concrete_fields:
            if f.is_relation and f.name in out and out[f.name] is not None:
                out[f"{f.name}__label"] = str(getattr(instance, f.name))
        return out


@dataclass
class Resource:
    name: str
    model: type
    label: str
    singular: str
    read: str
    fields: str
    write: str | None = None
    editable_fields: str = ""
    list_fields: str = ""
    filters: str = ""
    order: str = "-created_at"
    help: str = ""
    project_path: str | None = None
    can_edit: Callable = lambda obj: True
    extra: dict[str, Callable] = field(default_factory=dict)
    before_save: Callable = lambda obj: None
    after_save: Callable = lambda obj, created: None
    creatable: bool = True
    section: str = "more"

    def queryset(self, org, membership):
        qs = self.model.objects.filter(org=org)
        relations = [
            f.name for f in self.model._meta.concrete_fields if f.is_relation and f.name in self.fields.split()
        ]
        qs = qs.select_related(*relations) if relations else qs
        return self.scope(qs, membership)

    def scope(self, qs, membership):
        if self.project_path and not can(membership, "project.all"):
            lookup = f"{self.project_path}__" if self.project_path != "self" else ""
            mine = Q(**{f"{lookup}director": membership.user}) | Q(**{f"{lookup}team": membership.user})
            qs = qs.filter(mine).distinct()
        return qs


RESOURCES: dict[str, Resource] = {}
_URLS: list = []
COMMANDS: dict[str, dict] = {}
QUERIES: dict[str, dict] = {}


def by_model(model_label: str) -> Resource | None:
    return next((r for r in RESOURCES.values() if r.model._meta.label_lower == model_label), None)


def enter(request, org_id):
    """Resolve company and membership. In practice, `persona` lets the learner act as another role."""
    memberships = Membership.objects.select_related("org", "user").prefetch_related("grants")
    membership = memberships.filter(org_id=org_id, user=request.user, active=True).first()
    if membership is None:
        raise NotFound()
    persona = request.session.get("persona")
    if membership.org.practice and persona:
        membership = memberships.filter(org_id=org_id, id=persona, active=True).first() or membership
    ctx = current()
    ctx.org, ctx.membership, ctx.user = membership.org, membership, membership.user
    return ctx


class OrgView(APIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self.ctx = enter(request, kwargs["org_id"])


def lock_company(org):
    # shortcut: one writer per company; split into finer locks if a single company outgrows it.
    if connection.vendor == "postgresql":
        Organization.objects.select_for_update().get(pk=org.pk)


def snapshot(obj, names):
    out = {}
    for name in names:
        value = getattr(obj, obj._meta.get_field(name).attname if name in _field_names(obj) else name, None)
        out[name] = value if isinstance(value, bool | int | list | dict | None) else str(value)
    return out


def _field_names(obj):
    return {f.name for f in obj._meta.get_fields()}


def _serializer(res: Resource, names: str, tag: str):
    meta = type("Meta", (), {"model": res.model, "fields": names.split(), "ref_name": f"{res.model.__name__}{tag}"})
    return type(f"{res.model.__name__}{tag}Serializer", (OrgSerializer,), {"Meta": meta})


def register(res: Resource):
    RESOURCES[res.name] = res
    if not res.list_fields:  # a list shows what identifies the record; its page shows the rest
        names = res.fields.split()
        res.list_fields = " ".join([*names[:5], *(["status"] if "status" in names[5:] else [])])
    res.editable_fields = res.editable_fields or (res.fields if res.write else "")
    reader = _serializer(res, "id version created_at " + res.fields, "")
    writer = _serializer(res, res.editable_fields, "Input") if res.write else None

    def render(obj):
        out = reader(obj).data
        out["label"] = str(obj)
        for key, fn in res.extra.items():
            value = fn(obj)
            out[key] = value if isinstance(value, bool | int | list | dict | None) else str(value)
        out["can_edit"] = bool(res.write and can(current().membership, res.write) and res.can_edit(obj))
        return out

    res.render = render

    class ListView(OrgView):
        @extend_schema(
            operation_id=f"{res.name}_list",
            tags=[res.name],
            parameters=[OpenApiParameter(n, str) for n in ("q", "sort", "page", "page_size")],
            responses=reader(many=True),
        )
        def get(self, request, org_id):
            require(self.ctx.membership, res.read)
            qs = res.queryset(self.ctx.org, self.ctx.membership)
            return Response(paginate(request, apply_filters(res, qs, request.query_params), render, res.order))

        if res.write and res.creatable:

            @extend_schema(operation_id=f"{res.name}_create", tags=[res.name], request=writer, responses={201: reader})
            def post(self, request, org_id):
                require(self.ctx.membership, res.write)
                with transaction.atomic():
                    lock_company(self.ctx.org)
                    data = writer(data=request.data)
                    data.is_valid(raise_exception=True)
                    obj = _save(res, data, self.ctx.org)
                    audit(f"{res.name}.create", obj, **snapshot(obj, res.editable_fields.split()))
                return Response(render(obj), status=201)

    class DetailView(OrgView):
        def object(self, pk):
            obj = res.queryset(self.ctx.org, self.ctx.membership).filter(pk=pk).first()
            if obj is None:
                raise NotFound()
            return obj

        @extend_schema(operation_id=f"{res.name}_read", tags=[res.name], responses=reader)
        def get(self, request, org_id, pk):
            require(self.ctx.membership, res.read)
            return Response(render(self.object(pk)))

        if res.write:

            @extend_schema(operation_id=f"{res.name}_update", tags=[res.name], request=writer, responses=reader)
            def patch(self, request, org_id, pk):
                require(self.ctx.membership, res.write)
                with transaction.atomic():
                    lock_company(self.ctx.org)
                    obj = self.object(pk)
                    if not res.can_edit(obj):
                        raise Conflict(
                            "locked_record",
                            "Este registro ya fue confirmado y no se puede editar.",
                            next_action="Registra una corrección para conservar el original.",
                        )
                    check_version(request, obj)
                    names = res.editable_fields.split()
                    before = snapshot(obj, names)
                    data = writer(obj, data=request.data, partial=True)
                    data.is_valid(raise_exception=True)
                    obj = _save(res, data, self.ctx.org)
                    after = snapshot(obj, names)
                    diff = {k: [before[k], after[k]] for k in names if before[k] != after[k]}
                    audit(f"{res.name}.update", obj, reason=str(request.data.get("reason", "")), **diff)
                return Response(render(obj))

    _URLS.append(url(f"{BASE}{res.name}", ListView.as_view()))
    _URLS.append(url(f"{BASE}{res.name}/<uuid:pk>", DetailView.as_view()))
    return res


def _save(res, data, org):
    created = data.instance is None
    obj = data.instance or res.model(org=org)
    many = {f.name for f in res.model._meta.many_to_many}
    for key, value in data.validated_data.items():
        if key not in many:
            setattr(obj, key, value)
    res.before_save(obj)
    # Only what the person can edit is reported as a form error; database constraints cover the rest.
    obj.full_clean(exclude={f.name for f in res.model._meta.fields} - set(res.editable_fields.split()))
    obj.save()
    for key in many & data.validated_data.keys():
        getattr(obj, key).set(data.validated_data[key])
    res.after_save(obj, created)
    return obj


def apply_filters(res, qs, params):
    if q := params.get("q", "").strip():
        entries = SearchEntry.objects.filter(org=current().org, model=res.model._meta.label_lower)
        for word in normalize(q).split():
            entries = entries.filter(text__contains=word)
        qs = qs.filter(pk__in=entries.values("object_id"))
    allowed = set((res.filters + " " + res.fields).split()) | {"id"}
    for key, value in params.items():
        base, _, op = key.partition("__")
        if base not in allowed or op not in ("", "gte", "lte", "in", "isnull") or value == "":
            continue
        try:
            if op == "in":
                value = value.split(",")
            if op == "isnull":
                value = value == "true"
            qs = qs.filter(**{key: value})
        except (ValueError, TypeError, serializers.ValidationError) as exc:
            raise DomainError("bad_filter", f"El filtro «{base}» no tiene un valor válido.", status=400) from exc
    return qs


def paginate(request, qs, render, order):
    order = request.query_params.get("sort") or order
    names = {f.name for f in qs.model._meta.concrete_fields}
    if order.lstrip("-") not in names:
        raise DomainError("bad_order", "No se puede ordenar por ese campo.", status=400)
    try:
        page = max(1, int(request.query_params.get("page", 1)))
        size = min(200, max(1, int(request.query_params.get("page_size", 25))))
    except ValueError as exc:
        raise DomainError("bad_page", "La página debe ser un número.", status=400) from exc
    total = qs.count()
    rows = qs.order_by(order, "pk")[(page - 1) * size : page * size]
    return {"count": total, "page": page, "page_size": size, "results": [render(o) for o in rows]}


REAUTH_SECONDS = 10 * 60


def recent_login(request, org=None):
    """Sensitive actions ask for the password again. Practice has nothing at stake, so it does not."""
    if org is not None and org.practice:
        return
    if time.time() - request.session.get("reauth_at", 0) > REAUTH_SECONDS:
        raise DomainError(
            "reauth_required", "Escribe tu contraseña para confirmar que eres tú.", status=403, retryable=True
        )


def check_version(request, obj):
    sent = request.headers.get("If-Match", "").strip('"')
    if not sent:
        raise DomainError(
            "version_required", "Falta indicar qué versión del registro revisaste.", status=428, retryable=True
        )
    if sent != str(obj.version):
        raise Conflict(
            "version_conflict",
            "Este registro cambió desde que lo abriste.",
            next_action="Compara los cambios y decide cuál conservar.",
            current_version=obj.version,
        )


class OrgKey(serializers.PrimaryKeyRelatedField):
    """Reference to a record of the current company; unknown and foreign ids fail alike."""

    def get_queryset(self):
        return super().get_queryset().filter(org=current().org)


def ref(model, required=True):
    return OrgKey(queryset=model.objects.all(), required=required, allow_null=not required)


def command(
    path: str,
    *,
    cap: str,
    body: type[serializers.Serializer] | None = None,
    on: str | None = None,
    summary: str = "",
    method: str = "post",
    financial: bool = True,
    risky: bool = False,
):
    """Register fn(ctx, obj, data) as POST {path}.

    One transaction holds the idempotency record, the business change and its audit entry. `on` names the
    resource that `{id}` refers to; its scope applies, so a hidden record answers like a missing one.
    """

    def decorate(fn):
        name = re.sub(r"<\w+:pk>", "{id}", path)
        COMMANDS[name] = {
            "cap": cap,
            "summary": summary,
            "financial": financial,
            "on": on,
            "body": body,
            "risky": risky,
        }

        class CommandView(OrgView):
            @extend_schema(
                operation_id=name.replace("/{id}", "").replace("/", "_").replace("-", "_"),
                tags=[path.split("/")[0]],
                summary=summary,
                description=f"Permiso: `{cap}`." + (" Exige `Idempotency-Key`." if financial else ""),
                request=body,
                responses={200: dict},
                parameters=[OpenApiParameter("Idempotency-Key", str, "header", required=financial)]
                + ([OpenApiParameter("If-Match", str, "header", required=True)] if on else []),
            )
            def post(self, request, org_id, pk=None):
                ctx = self.ctx
                require(ctx.membership, cap)
                if risky:
                    recent_login(request, ctx.org)
                key = request.headers.get("Idempotency-Key", "")[:80]
                if financial and not key:
                    raise DomainError("idempotency_required", "Falta la clave de operación.", status=428)
                raw = json.dumps([request.path, ctx.user.pk, request.data], sort_keys=True, default=str)
                digest = hashlib.sha256(raw.encode()).hexdigest()
                with transaction.atomic():
                    lock_company(ctx.org)
                    if key and (seen := IdempotencyKey.objects.filter(org=ctx.org, key=key).first()):
                        if seen.request_hash != digest:
                            raise Conflict("idempotency_reused", "Esta clave de operación ya se usó con otros datos.")
                        return Response(seen.response, status=seen.status, headers={"Idempotent-Replay": "true"})
                    obj = None
                    if on:
                        res = RESOURCES[on]
                        obj = res.queryset(ctx.org, ctx.membership).filter(pk=pk).first()
                        if obj is None:
                            raise NotFound()
                        check_version(request, obj)
                    data = {}
                    if body:
                        serializer = body(data=request.data)
                        serializer.is_valid(raise_exception=True)
                        data = serializer.validated_data
                    result = fn(ctx, obj, data) if on or pk is None else fn(ctx, None, data, pk=pk)
                    audit(re.sub(r"/?<\w+:pk>", "", path), obj, reason=str(data.get("reason", "")))
                    payload = _payload(result)
                    if key:
                        IdempotencyKey.objects.create(
                            org=ctx.org, key=key, request_hash=digest, status=200, response=payload
                        )
                return Response(payload)

        _URLS.append(url(BASE + path, CommandView.as_view()))
        return fn

    return decorate


def _payload(result):
    if isinstance(result, OrgModel):
        res = by_model(result._meta.label_lower)
        result = type(result).objects.get(pk=result.pk)
        result = {**res.render(result), "resource": res.name} if res else {"id": str(result.pk), "label": str(result)}
    return json.loads(json.dumps(plain(result)))


def plain(value):
    """JSON-ready copy with money as strings."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [plain(v) for v in value]
    if value is None or isinstance(value, bool | int | str):
        return value
    return str(value)


def query(path: str, *, cap: str, summary: str = "", params: tuple[str, ...] = ()):
    """Register fn(ctx, request, **path kwargs) as a side-effect-free GET."""

    def decorate(fn):
        QUERIES[re.sub(r"<\w+:(\w+)>", lambda m: "{id}" if m[1] == "pk" else f"{{{m[1]}}}", path)] = {
            "cap": cap,
            "summary": summary,
            "params": params,
        }

        class QueryView(OrgView):
            @extend_schema(
                operation_id="get_" + path.replace("<uuid:pk>", "id").replace("<str:key>", "key").replace("/", "_"),
                tags=[path.split("/")[0]],
                summary=summary,
                parameters=[OpenApiParameter(p, str) for p in params],
                responses={200: dict},
            )
            def get(self, request, org_id, **kwargs):
                require(self.ctx.membership, cap)
                result = fn(self.ctx, request, **kwargs)
                return result if hasattr(result, "status_code") else Response(plain(result))

        _URLS.append(url(BASE + path, QueryView.as_view()))
        return fn

    return decorate


def find(resource: str, ctx, pk):
    """Fetch through the resource scope and its read permission."""
    res = RESOURCES[resource]
    if not can(ctx.membership, res.read):
        raise Forbidden()
    obj = res.queryset(ctx.org, ctx.membership).filter(pk=pk).first()
    if obj is None:
        raise NotFound()
    return obj


def urls():
    # Fixed paths go before "<resource>/<uuid>" ones; Django converters already keep them apart.
    return _URLS


class Reason(serializers.Serializer):
    reason = serializers.CharField(min_length=5, error_messages={"min_length": "Explica el motivo en una frase."})


class ActionNote(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True)
