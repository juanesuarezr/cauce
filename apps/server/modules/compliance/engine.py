"""Versioned rules as data. Expressions are a small typed tree; nothing from a file is ever executed as code."""

import json
import operator
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from cauce.paths import RESOURCES
from core.context import current
from core.errors import Conflict, DomainError
from core.jobs import emit
from django.db.models import Q

from .models import RuleUse, RuleVersion

MAX_DEPTH = 12
NUMERIC = {"add", "sub", "mul", "div", "min", "max"}
CALC = {"add": operator.add, "sub": operator.sub, "mul": operator.mul, "div": operator.truediv, "min": min, "max": max}
COMPARE = {"gt", "gte", "lt", "lte"}


class BadExpression(ValueError):
    pass


def evaluate(node, facts: dict, depth=0):
    if depth > MAX_DEPTH or not isinstance(node, dict) or len(node) != 1:
        raise BadExpression("La expresión no tiene una forma permitida")
    ((op, arg),) = node.items()
    if op == "num":
        try:
            return Decimal(str(arg))
        except InvalidOperation as exc:
            raise BadExpression("Número inválido") from exc
    if op == "text" and isinstance(arg, str):
        return arg
    if op == "var":
        if arg not in facts or facts[arg] in (None, ""):
            raise DomainError(
                "fact_missing",
                f"Falta el dato «{arg}» para aplicar la regla.",
                fields={str(arg): "Completa este dato."},
            )
        value = facts[arg]
        return value if isinstance(value, str | bool) else Decimal(value)
    if not isinstance(arg, list):
        raise BadExpression("Operación mal formada")
    if op == "if":
        if len(arg) != 3:
            raise BadExpression("«if» necesita tres partes")
        return evaluate(arg[1] if evaluate(arg[0], facts, depth + 1) else arg[2], facts, depth + 1)
    values = [evaluate(a, facts, depth + 1) for a in arg]
    if op == "eq" and len(values) == 2:
        return values[0] == values[1]
    if op in ("and", "or") and all(isinstance(v, bool) for v in values):
        return all(values) if op == "and" else any(values)
    if op == "not" and len(values) == 1 and isinstance(values[0], bool):
        return not values[0]
    if not values or not all(isinstance(v, Decimal) for v in values):
        raise BadExpression("La operación mezcla tipos distintos")
    if op in COMPARE and len(values) == 2:
        a, b = values
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op not in NUMERIC:
        raise BadExpression(f"Operación no permitida: {op}")
    out = values[0]
    for v in values[1:]:
        if op == "div" and v == 0:
            raise DomainError("division_by_zero", "La regla divide por cero con estos datos.")
        out = CALC[op](out, v)
    return out


STEP = {"cent": Decimal("0.01"), "peso": Decimal(1), "thousand": Decimal(1000)}


def rounded(value: Decimal, how: str) -> Decimal:
    step = STEP[how]
    return ((value / step).quantize(Decimal(1), ROUND_HALF_UP) * step).quantize(Decimal("0.01"))


def compute(rule: RuleVersion, facts: dict) -> Decimal:
    missing = [f for f in rule.requires if facts.get(f) in (None, "")]
    if missing:
        raise DomainError(
            "fact_missing", "Faltan datos para aplicar la regla.", fields={f: "Completa este dato." for f in missing}
        )
    value = evaluate(rule.formula, facts)
    if not isinstance(value, Decimal):
        raise BadExpression("El cálculo debe producir un número")
    return rounded(value, rule.rounding)


def select(org, key: str, on: date, facts: dict) -> RuleVersion:
    """Exactly one applicable version for the date of the fact, or a clear stop."""
    states = ["verified", "example"] if org.practice else ["verified"]
    known = RuleVersion.objects.filter(org=org, key=key)
    dated = known.filter(status__in=states, valid_from__isnull=False, valid_from__lte=on).filter(
        Q(valid_to__isnull=True) | Q(valid_to__gte=on)
    )
    fits = [r for r in dated if not r.applies or evaluate(r.applies, facts) is True]
    if len(fits) == 1:
        return fits[0]
    title = known.values_list("title", flat=True).first() or key
    if not fits:
        raise DomainError(
            "rule_missing",
            f"No hay una regla validada de «{title}» para el {on:%d/%m/%Y}. Este paso queda detenido.",
            next_action="Pide a contabilidad que valide la regla con su fuente oficial, o registra el valor con su soporte.",
            rule=key,
        )
    raise Conflict(
        "rule_conflict",
        f"Hay {len(fits)} reglas de «{title}» que aplican el mismo día. Contabilidad debe decidir cuál rige.",
    )


def apply(org, key: str, on: date, facts: dict, context="") -> tuple[Decimal, RuleVersion]:
    rule = select(org, key, on, facts)
    value = compute(rule, facts)
    RuleUse.objects.create(
        rule=rule, fact_date=on, facts=json.loads(json.dumps(facts, default=str)), result=value, context=context[:160]
    )
    return value, rule


def check_examples(rule: RuleVersion) -> list[str]:
    errors = []
    for i, case in enumerate(rule.examples, 1):
        try:
            facts = {
                k: v if isinstance(v, bool) or not _number(v) else Decimal(str(v)) for k, v in case["facts"].items()
            }
            applies = not rule.applies or evaluate(rule.applies, facts)
            if applies != case.get("applies", True):
                errors.append(f"Caso {i}: la condición dio {'sí' if applies else 'no'}.")
            elif applies and compute(rule, facts) != Decimal(str(case["result"])):
                errors.append(f"Caso {i}: se esperaba {case['result']} y dio {compute(rule, facts)}.")
        except (BadExpression, DomainError, KeyError) as exc:
            errors.append(f"Caso {i}: {getattr(exc, 'message', exc)}")
    return errors


def _number(v):
    try:
        Decimal(str(v))
    except InvalidOperation:
        return False
    return True


def verify(rule: RuleVersion) -> RuleVersion:
    gaps = {
        f: "Completa este dato."
        for f in ("authority", "source_url", "section", "valid_from", "checked_at")
        if not getattr(rule, f)
    }
    if len(rule.examples) < 1:
        gaps["examples"] = "Agrega al menos un caso de prueba."
    if rule.status == "example" and not rule.org.practice:
        gaps["status"] = "Es un ejemplo para practicar. Crea una versión propia con la fuente oficial."
    if gaps:
        raise DomainError("rule_incomplete", "La regla no se puede validar todavía.", fields=gaps)
    if errors := check_examples(rule):
        raise DomainError("rule_examples_fail", "Los casos de prueba no coinciden: " + " ".join(errors))
    same = RuleVersion.objects.filter(org=rule.org, key=rule.key, status="verified", applies=rule.applies).exclude(
        pk=rule.pk
    )
    for other in same:
        if (rule.valid_to is None or other.valid_from <= rule.valid_to) and (
            other.valid_to is None or other.valid_to >= rule.valid_from
        ):
            raise Conflict("rule_overlap", f"Se cruza con la versión {other.number}. Ponle fecha final a la anterior.")
    rule.status, rule.verified_by = "verified", current().user
    rule.save()
    emit("rule.changed", rule)
    return rule


def load_library(org):
    """Copy bundled rules into a company. Examples stay examples: real companies cannot calculate with them."""
    for path in sorted((RESOURCES / "rules" / "co").glob("*.json")):
        for r in json.loads(path.read_text(encoding="utf-8"))["rules"]:
            fields = {k: v for k, v in r.items() if k not in ("key", "number")}
            for k in ("valid_from", "valid_to", "checked_at", "published_at"):
                if fields.get(k):
                    fields[k] = date.fromisoformat(fields[k])
            RuleVersion.objects.get_or_create(org=org, key=r["key"], number=r["number"], defaults=fields)
