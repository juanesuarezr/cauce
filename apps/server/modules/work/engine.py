"""Turns definitions into runs: one per company, period and episode, recomputed from live data."""

from datetime import date, timedelta
from decimal import Decimal

from core.context import acting, current
from core.errors import Conflict, DomainError
from core.jobs import emit
from core.models import audit
from core.money import ZERO
from django.db import transaction
from django.utils import timezone

from .catalog import VERSION, Definition, applicability, definitions
from .detectors import Scan, run
from .models import TaskRun

MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
WAITING = {
    "payments:approval": "approval",
    "payments:unconfirmed": "waiting",
    "invoices_state:fiscal": "waiting",
    "acceptance": "waiting",
}
MISSING = {"profile", "requirements", "suppliers", "employees", "equipment_card", "contract_card", "invoice_data"}
OPEN = ["review", "missing", "ready", "approval", "progress", "waiting", "blocked"]


def window(cadence: str, today: date):
    """Period key, start, end and due date for a definition's cadence."""
    y, m = today.year, today.month
    if cadence == "year":
        return f"{y}", date(y, 1, 1), date(y, 12, 31), date(y, 12, 31)
    if cadence == "week":
        monday = today - timedelta(days=today.weekday())
        return f"{monday:%G-S%V}", monday - timedelta(days=28), monday + timedelta(days=6), monday + timedelta(days=4)
    if cadence in ("month", "quarter", "half"):
        size = {"month": 1, "quarter": 3, "half": 6}[cadence]
        first = (m - 1) // size * size + 1
        end = (date(y + (first + size > 12), (first + size - 1) % 12 + 1, 1)) - timedelta(days=1)
        name = f"{y}-{first:02d}" if size == 1 else f"{y}-{'T' if size == 3 else 'M'}{(first - 1) // size + 1}"
        return name, date(y, first, 1), end, end + timedelta(days=5)
    return "vigente", date(2000, 1, 1), today, None


def evaluate(org, d: Definition, today=None):
    today = today or date.today()
    period, start, end, due = window(d.cadence, today)
    examined, findings = run(d.check, Scan(org, start, end))
    latest = TaskRun.objects.filter(org=org, definition=d.id, period=period).order_by("-episode").first()
    impact = sum((Decimal(f["amount"]) for f in findings), ZERO)
    facts = {
        "findings": findings,
        "count": len(findings),
        "examined": examined,
        "impact": f"{impact:.2f}",
        "last_checked": timezone.now(),
    }
    open_run = latest if latest and latest.state in OPEN else None

    if latest and latest.state == "not_applicable":
        return latest
    if findings:
        if (
            open_run is None
            and latest
            and latest.decided_by_id
            and not latest.auto
            and _same(latest.findings, findings)
        ):
            return latest  # a person already decided on exactly these findings
        state = WAITING.get(d.check) or ("missing" if d.check.partition(":")[0] in MISSING else "review")
        if open_run:
            if open_run.state not in ("progress", "blocked"):
                open_run.state = state
            return _store(open_run, facts)
        return TaskRun.objects.create(
            org=org,
            definition=d.id,
            definition_version=VERSION,
            period=period,
            due_date=due,
            state=state,
            episode=latest.episode + 1 if latest else 1,
            **facts,
        )
    if open_run is None and (latest or not examined):
        return latest
    # No findings. Event tasks were already approved record by record; periodic P/H/E work needs a person's conclusion.
    needs_person = d.mode != "A" and d.cadence not in ("open", "week")
    target = open_run or TaskRun(org=org, definition=d.id, definition_version=VERSION, period=period, due_date=due)
    target.state = "ready" if needs_person else "resolved"
    if not needs_person:
        target.auto, target.decided_at = True, timezone.now()
        target.decision = f"Revisamos {examined} registros y no quedó ninguno pendiente."
    return _store(target, facts)


def _same(a, b):
    key = lambda rows: {(f["id"], f["label"], f["detail"], f["amount"]) for f in rows}  # noqa: E731
    return key(b) <= key(a)


def _store(obj, facts):
    changed = (
        obj._state.adding
        or any(getattr(obj, k) != v for k, v in facts.items() if k != "last_checked")
        or (TaskRun.objects.filter(pk=obj.pk).values_list("state", flat=True).first() != obj.state)
    )
    for k, v in facts.items():
        setattr(obj, k, v)
    if changed:
        obj.save()
    else:
        TaskRun.objects.filter(pk=obj.pk).update(last_checked=facts["last_checked"])
    return obj


def refresh(org, today=None):
    """Recheck every applicable definition. Safe to repeat: same data, same runs."""
    out = {"evaluated": 0, "open": 0}
    with transaction.atomic(), acting(org=org, origin="motor de tareas"):
        for d in definitions().values():
            if applicability(org, d) != "yes":
                TaskRun.objects.filter(org=org, definition=d.id, state__in=OPEN).update(
                    state="not_applicable", decision="Ya no aplica según el perfil de la empresa."
                )
                continue
            r = evaluate(org, d, today)
            out["evaluated"] += 1
            out["open"] += bool(r and r.state in OPEN)
        _close_past(org, today or date.today())
    org.policies["tasks_at"] = timezone.now().isoformat()
    type(org).objects.filter(pk=org.pk).update(policies=org.policies)
    return out


def _close_past(org, today):
    """Weekly runs do not pile up: the current week's run carries the same live findings."""
    current_week = window("week", today)[0]
    weekly = [d.id for d in definitions().values() if d.cadence == "week"]
    TaskRun.objects.filter(org=org, definition__in=weekly, state__in=OPEN).exclude(period=current_week).update(
        state="resolved", auto=True, decision="Continúa en la revisión de la semana actual."
    )


TRANSITIONS = {
    "progress": {"review", "missing", "ready", "blocked", "waiting"},
    "waiting": {"review", "missing", "ready", "progress"},
    "blocked": {"review", "missing", "ready", "progress", "waiting"},
    "resolved": {"review", "missing", "ready", "progress", "waiting", "blocked"},
    "not_applicable": {"review", "missing", "ready", "blocked"},
    "review": {"resolved", "not_applicable", "blocked", "progress"},
}


def move(task: TaskRun, state: str, decision: str, accept_findings=False):
    d = definitions()[task.definition]
    if task.state not in TRANSITIONS.get(state, ()):
        raise Conflict("bad_transition", f"Una tarea «{task.get_state_display()}» no puede pasar a ese estado.")
    if state in ("resolved", "not_applicable"):
        if len(decision.strip()) < 5:
            raise DomainError(
                "decision_required",
                "Escribe la conclusión en una frase.",
                fields={"decision": "Explica qué revisaste."},
            )
        if state == "resolved":
            period, start, end, _ = window(d.cadence, date.today())
            if period == task.period:
                task.examined, task.findings = run(d.check, Scan(task.org, start, end))
                task.count = len(task.findings)
            if task.count and not accept_findings:
                raise DomainError(
                    "findings_left",
                    f"Todavía hay {task.count} pendientes en esta tarea.",
                    next_action="Resuélvelos, o confirma que los aceptas y explica por qué.",
                    findings=task.count,
                )
        task.decided_by, task.decided_at, task.auto = current().user, timezone.now(), False
    task.state, task.decision = state, decision
    task.save()
    audit(f"task.{state}", task, reason=decision, definition=task.definition, period=task.period)
    emit("task.changed", task, state=state)
    return task


def to_confirm(org):
    return [d for d in definitions().values() if applicability(org, d) == "unknown"]


def period_label(key):
    if len(key) == 7 and key[5:].isdigit():
        return f"{MONTHS[int(key[5:]) - 1]} de {key[:4]}"
    return {"vigente": "Ahora"}.get(
        key, key.replace("-S", " · semana ").replace("-T", " · trimestre ").replace("-M", " · semestre ")
    )
