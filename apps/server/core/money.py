"""Exact numbers. The database stores scaled integers; Python code only ever sees Decimal."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import models

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
MAX_INT = 2**63 - 1


def money(value) -> Decimal:
    """Round half up to cents. The single rounding rule of the domain (documented in docs/adr/0002)."""
    if isinstance(value, float):
        raise TypeError("Los importes no aceptan coma flotante")
    return Decimal(value).quantize(CENT, ROUND_HALF_UP)


def cop(value) -> str:
    """$26.200.000 or $33.333,34"""
    value = money(value)
    text = f"{abs(value):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return ("-" if value < 0 else "") + "$" + text.removesuffix(",00")


def split_exact(amount: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Distribute cents proportionally; leftover cents go one by one to the first positive weights."""
    weights = [Decimal(w) for w in weights]
    total = sum(weights, Decimal(0))
    if not weights or total <= 0 or any(w < 0 for w in weights):
        raise ValueError("La base de reparto debe ser positiva")
    cents = int(money(amount).scaleb(2))
    sign, cents = (-1 if cents < 0 else 1), abs(cents)
    shares = [int(cents * w / total) for w in weights]
    order = [i for i, w in enumerate(weights) if w > 0]
    left = cents - sum(shares)
    for step in range(left):
        shares[order[step % len(order)]] += 1
    return [Decimal(sign * s).scaleb(-2) for s in shares]


class ScaledDecimalField(models.BigIntegerField):
    """Decimal persisted as an integer. SQLite would otherwise keep decimals as binary floats."""

    def __init__(self, *args, places=6, **kwargs):
        self.places = places
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, path, args, {**kwargs, "places": self.places}

    def from_db_value(self, value, expression, connection):
        return None if value is None else Decimal(int(value)).scaleb(-self.places)

    def to_python(self, value):
        if value is None or isinstance(value, Decimal):
            return value
        if isinstance(value, float):
            raise ValidationError("Usa un número decimal exacto.")
        try:
            return Decimal(value)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError("Escribe un número válido.") from exc

    def get_prep_value(self, value):
        if value is None or hasattr(value, "resolve_expression"):
            return value
        value = self.to_python(value)
        if not value.is_finite():
            raise ValidationError("El número está fuera del rango admitido.")
        scaled = value.scaleb(self.places)
        if scaled != scaled.to_integral_value():
            raise ValidationError(f"Se admiten máximo {self.places} decimales.")
        if abs(scaled) > MAX_INT:
            raise ValidationError("El número está fuera del rango admitido.")
        return int(scaled)

    def validate(self, value, model_instance):
        super().validate(value, model_instance)
        self.get_prep_value(value)

    def run_validators(self, value):  # Integer range validators do not apply to the decimal view.
        return


class MoneyField(ScaledDecimalField):
    def __init__(self, *args, **kwargs):
        kwargs["places"] = 2
        super().__init__(*args, **kwargs)
