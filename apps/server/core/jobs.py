"""Durable background work on the same database: lease, bounded retries, idempotent delivery."""

import logging
import threading
from datetime import timedelta

from django.db import close_old_connections, transaction
from django.db.models import F, Q
from django.utils import timezone

from .context import acting
from .models import Job

log = logging.getLogger("cauce")
HANDLERS = {}
MAX_ATTEMPTS = 5
LEASE = timedelta(minutes=5)


def handles(kind):
    def decorate(fn):
        HANDLERS.setdefault(kind, []).append(fn)
        return fn

    return decorate


def enqueue(org, kind, key, payload=None, run_after=None):
    job, _ = Job.objects.get_or_create(
        org=org,
        key=f"{kind}:{key}"[:160],
        defaults={"kind": kind, "payload": payload or {}, "run_after": run_after or timezone.now()},
    )
    return job


def emit(event, obj, key="", **payload):
    """Record a domain event in the same transaction as the change that caused it."""
    data = {"model": obj._meta.label_lower, "id": str(obj.pk), **payload}
    return enqueue(obj.org, event, f"{obj.pk}:{key or obj.version}", data)


def claim(org=None, ahead=timedelta(0)):
    now = timezone.now()
    ready = Q(state="queued", run_after__lte=now + ahead) | Q(state="running", lease_until__lt=now)
    if org:
        ready &= Q(org=org)
    with transaction.atomic():
        job = Job.objects.filter(ready).order_by("run_after", "id").first()
        if job is None:
            return None
        took = Job.objects.filter(ready, pk=job.pk, attempts=job.attempts).update(
            state="running", lease_until=now + LEASE, attempts=F("attempts") + 1
        )
        if not took:
            return None
    job.refresh_from_db()
    return job


def run_one(**which) -> bool:
    job = claim(**which)
    if job is None:
        return False
    try:
        # The effect and the "done" mark commit together, so a repeated delivery finds nothing to do.
        with transaction.atomic(), acting(org=job.org, origin="automatización"):
            result = {}
            for fn in HANDLERS.get(job.kind, []) + HANDLERS.get("*", []):
                result[fn.__name__] = fn(job)
            job.state, job.result, job.error = "done", {k: v for k, v in result.items() if v}, ""
            job.finished_at = timezone.now()
            job.save()
    except Exception as exc:  # noqa: BLE001 - every failure must be recorded and bounded
        log.error("job %s failed: %s", job.kind, type(exc).__name__, exc_info=exc)
        job.refresh_from_db()
        job.state = "failed" if job.attempts >= MAX_ATTEMPTS else "queued"
        job.run_after = timezone.now() + timedelta(seconds=10 * 4**job.attempts)
        job.error = str(getattr(exc, "message", "") or type(exc).__name__)[:300]
        job.save()
    return True


def drain(limit=10_000, **which):
    done = 0
    while done < limit and run_one(**which):
        done += 1
    return done


def worker(stop: threading.Event, tick=None):
    while not stop.is_set():
        close_old_connections()
        try:
            if tick:
                tick()
            busy = run_one()
        except Exception as exc:  # noqa: BLE001 - keep the worker alive; the job keeps its own error
            log.error("worker: %s", type(exc).__name__, exc_info=exc)
            busy = False
        if not busy:
            stop.wait(2)
