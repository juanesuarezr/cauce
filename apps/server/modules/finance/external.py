"""Calls to providers in three short steps: record identity, call with no transaction open, record the answer."""

import uuid

from core.errors import Conflict, DomainError
from core.models import InboxEvent, audit
from django.db import transaction
from integrations import ADAPTERS, NoAnswer

from .models import ExternalAttempt, FiscalEvent, Invoice, PaymentIntent
from .services import confirm_payment, mark_sent, payment_returned, post_invoice

TERMINAL = {"confirmed", "rejected"}


def channel(org):
    from modules.work.backup import outputs_paused

    if outputs_paused():
        raise DomainError(
            "outputs_paused",
            "Restauraste una copia. Las salidas están en pausa para no repetir envíos ni pagos.",
            next_action="Revisa lo pendiente en Más › Copias y reactívalas.",
        )
    # A real company has no transmitting adapter: nothing can leave until its owner installs and authorizes one.
    if not org.practice:
        raise DomainError(
            "no_channel",
            "Tu empresa no tiene un canal externo habilitado.",
            next_action="Exporta la instrucción, hazla en el canal oficial y registra el comprobante.",
        )
    return ADAPTERS["simulator"]


def start(obj, operation) -> ExternalAttempt:
    """Must commit before the call, so a crash leaves a trace of what may have been sent."""
    live = ExternalAttempt.objects.filter(
        org=obj.org, model=obj._meta.label_lower, object_id=obj.pk, operation=operation
    )
    if live.filter(status__in=["started", "unknown"]).exists():
        raise Conflict(
            "uncertain",
            "Enviamos la solicitud y aún no tenemos respuesta. Verificaremos su estado antes de intentar de nuevo.",
            next_action="Consultar estado",
        )
    return ExternalAttempt.objects.create(
        org=obj.org,
        provider=channel(obj.org).name,
        operation=operation,
        external_key=uuid.uuid4().hex,
        model=obj._meta.label_lower,
        object_id=obj.pk,
    )


def begin_payment(p):
    mark_sent(p)
    return start(p, "payment")


def begin_invoice(inv):
    if inv.prep_status != "ready":
        raise Conflict("not_ready", "Primero revisa y prepara la factura.")
    attempt = start(inv, "invoice")
    if not inv.number:
        from core.models import next_number

        inv.number = next_number(inv.org, "practice-invoice", "PRAC-")
    inv.fiscal_status = "sent"
    inv.save()
    return attempt


def call(attempt: ExternalAttempt, payload: dict):
    """Runs outside any transaction."""
    try:
        answer = ADAPTERS[attempt.provider].send(attempt.external_key, attempt.operation, payload)
    except NoAnswer:
        answer = {"state": "unknown"}
    with transaction.atomic():
        return settle_answer(ExternalAttempt.objects.get(pk=attempt.pk), answer)


def check_status(attempt: ExternalAttempt):
    answer = ADAPTERS[attempt.provider].status(attempt.external_key)
    if answer["state"] == "not_found":
        raise DomainError(
            "still_unknown",
            "El proveedor todavía no reconoce la solicitud. No la repitas: pide revisión de una persona.",
        )
    with transaction.atomic():
        return settle_answer(ExternalAttempt.objects.get(pk=attempt.pk), answer)


def target(attempt):
    model = {"finance.paymentintent": PaymentIntent, "finance.invoice": Invoice}[attempt.model]
    return model.objects.get(org=attempt.org, pk=attempt.object_id)


def settle_answer(attempt, answer):
    """Idempotent and never backwards: a confirmed state ignores later repeats."""
    obj = target(attempt)
    if attempt.status in TERMINAL:
        return obj
    from datetime import date

    state, reference = answer["state"], answer.get("id", "")
    attempt.status, attempt.response = {"unknown": "unknown"}.get(state, state), answer
    attempt.save()
    if isinstance(obj, PaymentIntent):
        if state == "unknown":
            obj.status = "unknown"
            obj.save()
        elif state == "confirmed":
            obj = confirm_payment(obj, date.today(), f"Práctica {reference}")
        else:
            obj = payment_returned(obj, date.today(), "Rechazado por el simulador")
        return obj
    if state == "confirmed":
        obj.fiscal_status, obj.prep_status = "practice", "issued"
        obj.save()
        FiscalEvent.objects.create(
            org=obj.org, invoice=obj, kind="validated", reference=reference, note="Práctica, sin validez fiscal"
        )
        return post_invoice(obj)
    obj.fiscal_status = "unknown" if state == "unknown" else "rejected"
    if state == "rejected":
        FiscalEvent.objects.create(
            org=obj.org, invoice=obj, kind="rejected", reference=reference, note="Rechazo simulado"
        )
    obj.save()
    return obj


def notification(org, provider, external_id, key):
    """A notice only prompts a status query. Its own content is never trusted as confirmation."""
    _, new = InboxEvent.objects.get_or_create(
        org=org, provider=provider, external_id=external_id, defaults={"payload": {"key": key}}
    )
    attempt = ExternalAttempt.objects.filter(org=org, provider=provider, external_key=key).first()
    if attempt is None:
        raise DomainError("unknown_attempt", "La notificación no corresponde a una solicitud nuestra.", status=404)
    if new and attempt.status not in TERMINAL:
        answer = ADAPTERS[provider].status(key)
        if answer["state"] in TERMINAL:
            settle_answer(attempt, answer)
    audit("external.notice", attempt, repeated=not new)
    return target(attempt)


def attempts_of(obj):
    return ExternalAttempt.objects.filter(org=obj.org, model=obj._meta.label_lower, object_id=obj.pk).order_by(
        "created_at"
    )
