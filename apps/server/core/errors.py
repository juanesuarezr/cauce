"""One error shape for the whole API: code, message, field_errors, next_action, correlation_id, retryable."""

import logging

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import Http404
from django.utils import timezone
from django.utils.formats import date_format
from rest_framework import exceptions
from rest_framework.response import Response

from .context import current

log = logging.getLogger("cauce")


class DomainError(Exception):
    status = 422

    def __init__(self, code, message, *, next_action="", fields=None, status=None, retryable=False, **extra):
        super().__init__(message)
        self.code, self.message, self.next_action = code, message, next_action
        self.fields, self.retryable, self.extra = fields or {}, retryable, extra
        if status:
            self.status = status


def Conflict(code, message, **kw):  # noqa: N802 - reads as an exception at call sites
    return DomainError(code, message, status=409, **kw)


def Forbidden(message="Tu perfil no permite hacer esto.", **kw):  # noqa: N802
    kw.setdefault("next_action", "Pide ayuda a quien administra los permisos.")
    return DomainError("forbidden", message, status=403, **kw)


def NotFound():  # noqa: N802 - same answer for missing and for hidden records
    return DomainError(
        "not_found", "No encontramos este registro.", status=404, next_action="Vuelve a la lista y búscalo de nuevo."
    )


def envelope(code, message, status, *, fields=None, next_action="", retryable=False, **extra):
    body = {
        "code": code,
        "message": message,
        "field_errors": fields or {},
        "next_action": next_action,
        "correlation_id": current().correlation_id,
        "retryable": retryable,
        **extra,
    }
    return Response(body, status=status)


def _flatten(detail, prefix=""):
    if isinstance(detail, dict):
        out = {}
        for key, value in detail.items():
            out |= _flatten(value, f"{prefix}.{key}" if prefix else str(key))
        return out
    if isinstance(detail, list) and detail and isinstance(detail[0], dict | list):
        out = {}
        for i, value in enumerate(detail):
            out |= _flatten(value, f"{prefix}.{i}")
        return out
    return {prefix or "form": " ".join(map(str, detail)) if isinstance(detail, list) else str(detail)}


def exception_handler(exc, context):
    if isinstance(exc, DomainError):
        return envelope(
            exc.code,
            exc.message,
            exc.status,
            fields=exc.fields,
            next_action=exc.next_action,
            retryable=exc.retryable,
            **exc.extra,
        )
    if isinstance(exc, ValidationError):
        exc = exceptions.ValidationError(getattr(exc, "message_dict", exc.messages))
    if isinstance(exc, exceptions.ValidationError):
        fields = {k: v for k, v in _flatten(exc.detail).items() if v and v != "{}"}
        return envelope(
            "validation_error",
            "Revisa los campos marcados.",
            400,
            fields=fields,
            next_action="Corrige los campos y vuelve a guardar.",
        )
    if isinstance(exc, IntegrityError):
        return envelope(
            "duplicate",
            "Ya existe un registro igual, o ese valor no está permitido.",
            409,
            next_action="Busca el registro existente antes de crear otro.",
        )
    if isinstance(exc, Http404):
        return exception_handler(NotFound(), context)
    if isinstance(exc, exceptions.NotAuthenticated | exceptions.AuthenticationFailed):
        return envelope("not_authenticated", "Tu sesión terminó.", 401, next_action="Entra de nuevo.")
    if isinstance(exc, exceptions.PermissionDenied | PermissionDenied):
        return envelope("forbidden", str(getattr(exc, "detail", "")) or "No tienes permiso.", 403)
    if isinstance(exc, exceptions.APIException):
        return envelope("request_error", str(exc.detail), exc.status_code)
    log.error("unhandled %s cid=%s", type(exc).__name__, current().correlation_id, exc_info=exc)
    return envelope(
        "internal_error",
        "No pudimos completar esta acción. Nada quedó guardado a medias.",
        500,
        next_action="Intenta de nuevo. Si se repite, comparte el identificador de soporte.",
        retryable=True,
    )


def on_day(moment) -> str:
    """«12 de mayo», in the company's time zone, for messages that recall when something happened."""
    return date_format(timezone.localtime(moment), r"j \d\e F").lower()
