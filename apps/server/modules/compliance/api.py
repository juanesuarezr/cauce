from decimal import Decimal, InvalidOperation

from core.api import Money, Reason, Resource, command, plain, query, register
from core.errors import Conflict, DomainError
from rest_framework import serializers

from . import engine, services
from .models import CorporateAct, Filing, Obligation, RuleVersion


def _rule_guard(rule):
    """Validated versions are immutable; changing the law means a new version."""
    if not rule._state.adding and RuleVersion.objects.get(pk=rule.pk).status in ("verified", "example"):
        raise Conflict("rule_locked", "Una versión validada no se edita. Crea una versión nueva.")
    try:
        engine.check_examples(rule)
    except engine.BadExpression as exc:
        raise DomainError("bad_expression", str(exc), fields={"formula": "Usa solo operaciones permitidas."}) from exc


register(
    Resource(
        "rules",
        RuleVersion,
        "Reglas fiscales y laborales",
        "regla",
        read="tax.read",
        write="tax.write",
        section="books",
        order="key",
        fields="key number title jurisdiction authority source_url section published_at valid_from valid_to checked_at status requires applies "
        "formula rounding exceptions examples verified_by",
        list_fields="title number jurisdiction valid_from valid_to status",
        editable_fields="key number title jurisdiction authority source_url section published_at valid_from valid_to checked_at requires applies "
        "formula rounding exceptions examples",
        filters="key status jurisdiction",
        can_edit=lambda r: r.status == "unverified",
        before_save=_rule_guard,
        extra={"uses": lambda r: r.uses.count(), "example_errors": engine.check_examples},
    )
)


def _obligation_guard(ob):
    if ob.official_date and not ob.official_source:
        raise DomainError(
            "source_required",
            "Una fecha oficial necesita su fuente.",
            fields={"official_source": "Indica la norma o el calendario. Si no lo tienes, usa solo la fecha interna."},
        )


register(
    Resource(
        "obligations",
        Obligation,
        "Obligaciones",
        "obligación",
        read="tax.read",
        write="tax.write",
        section="books",
        order="internal_date",
        fields="kind name jurisdiction period start end official_date official_source internal_date responsible status reason receipt filed_at paid",
        list_fields="name period jurisdiction internal_date status",
        editable_fields="kind name jurisdiction period start end official_date official_source internal_date responsible",
        filters="kind status jurisdiction",
        can_edit=lambda o: o.status in ("open", "prepared"),
        before_save=_obligation_guard,
        extra={"date_label": lambda o: o.date_label, "filing": lambda o: _filing(o)},
    )
)


def _filing(ob):
    f = Filing.objects.filter(obligation=ob).first()
    return (
        {
            "id": str(f.pk),
            "version": f.version,
            "status": f.status,
            "label": f.get_status_display(),
            "lines": f.lines,
            "note": f.note,
        }
        if f
        else None
    )


register(
    Resource(
        "filings",
        Filing,
        "Papeles de trabajo",
        "papel de trabajo",
        read="tax.read",
        fields="obligation lines status reviewed_by note",
        filters="status obligation",
        section="books",
    )
)
register(
    Resource(
        "corporate-acts",
        CorporateAct,
        "Actas, certificaciones y estimaciones",
        "decisión",
        read="tax.read",
        write="tax.write",
        section="books",
        fields="kind date title amount basis responsible posted",
        editable_fields="kind date title amount basis responsible",
        filters="kind",
        can_edit=lambda a: not a.posted,
        order="-date",
    )
)


class SimIn(serializers.Serializer):
    facts = serializers.DictField()


@command(
    "rules/<uuid:pk>/simulate",
    cap="tax.read",
    body=SimIn,
    on="rules",
    summary="Probar la regla con valores propios",
    financial=False,
)
def simulate(ctx, rule, data):
    facts = {}
    for k, v in data["facts"].items():
        try:
            facts[k] = v if isinstance(v, bool) else Decimal(str(v))
        except InvalidOperation:
            facts[k] = v
    if rule.applies and not engine.evaluate(rule.applies, facts):
        return {"applies": False, "result": None}
    return plain(
        {
            "applies": True,
            "result": engine.compute(rule, facts),
            "warning": "" if rule.status == "verified" else "Simulación con valores sin validar.",
        }
    )


@command(
    "rules/<uuid:pk>/verify",
    cap="tax.verify",
    body=Reason,
    on="rules",
    summary="Validar con fuente oficial y casos de prueba",
)
def verify(ctx, rule, data):
    return engine.verify(rule)


class EndIn(Reason):
    valid_to = serializers.DateField()


@command("rules/<uuid:pk>/end", cap="tax.verify", body=EndIn, on="rules", summary="Poner fecha final a una versión")
def end(ctx, rule, data):
    if rule.valid_from and data["valid_to"] < rule.valid_from:
        raise DomainError("bad_dates", "La fecha final es anterior al inicio.")
    late = rule.uses.filter(fact_date__gt=data["valid_to"])
    if late.exists():
        raise Conflict(
            "rule_used_later",
            f"Esta versión ya se usó {late.count()} veces después de esa fecha. Revisa esos registros primero.",
        )
    rule.valid_to = data["valid_to"]
    rule.save()
    return rule


@command(
    "obligations/<uuid:pk>/prepare",
    cap="tax.write",
    on="obligations",
    summary="Preparar el papel de trabajo desde los libros",
)
def prepare(ctx, ob, data):
    return services.prepare_filing(ob)


@command("filings/<uuid:pk>/review", cap="tax.verify", body=Reason, on="filings", summary="Revisión de otra persona")
def review(ctx, filing, data):
    return services.review_filing(filing, data["reason"])


class FiledIn(serializers.Serializer):
    receipt = serializers.CharField(max_length=160)
    date = serializers.DateField()
    paid = Money(required=False, allow_null=True)


@command(
    "obligations/<uuid:pk>/filed",
    cap="tax.write",
    body=FiledIn,
    on="obligations",
    summary="Registrar la presentación hecha en el canal oficial",
)
def filed(ctx, ob, data):
    return services.register_filed(ob, data["receipt"], data["date"], data.get("paid"))


@command(
    "obligations/<uuid:pk>/not-applicable",
    cap="tax.verify",
    body=Reason,
    on="obligations",
    summary="Decidir que no aplica, con motivo",
)
def not_applicable(ctx, ob, data):
    if ob.status == "filed":
        raise Conflict("closed_obligation", "Esta obligación ya se presentó.")
    ob.status, ob.reason = "not_applicable", data["reason"]
    ob.save()
    return ob


@command(
    "corporate-acts/<uuid:pk>/post", cap="ledger.write", on="corporate-acts", summary="Llevar la decisión a los libros"
)
def act_post(ctx, act, data):
    return services.post_act(act)


@query(
    "certificates/suppliers", cap="tax.read", summary="Retenciones practicadas por proveedor", params=("since", "until")
)
def supplier_certificates(ctx, request):
    from datetime import date

    since = date.fromisoformat(request.query_params.get("since") or f"{date.today().year}-01-01")
    until = date.fromisoformat(request.query_params.get("until") or str(date.today()))
    return {"since": since, "until": until, "results": services.withholding_certificates(ctx.org, since, until)}


@query("certificates/customers", cap="tax.read", summary="Certificados que nos deben entregar los clientes")
def customer_certificates(ctx, request):
    return {"results": services.customer_certificates(ctx.org)}
