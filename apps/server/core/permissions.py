"""Capabilities by role. Servers check capabilities; hidden links in the interface are only a courtesy."""

from datetime import date

from django.conf import settings

from .errors import Forbidden

ROLES = {
    "gerencia": "Gerencia",
    "administracion": "Administración",
    "contabilidad": "Contabilidad",
    "tesoreria": "Tesorería",
    "direccion_proyecto": "Dirección de proyecto",
    "laboratorio": "Laboratorio y campo",
    "calidad": "Calidad y dirección técnica",
    "talento_humano": "Talento humano",
    "auditoria": "Auditoría o revisoría",
    "tecnico": "Administración técnica",
}
_COMMON = "task.read task.resolve party.read document.read report.read "
_READ = (
    "project.read project.all lab.read bill.read invoice.read bank.read payment.read stock.read equipment.read "
    "ledger.read tax.read expense.read "
)
ROLE_CAPS = {
    role: frozenset(caps.split())
    for role, caps in {
        "gerencia": _COMMON + _READ + "project.write contract.approve claim.approve expense.approve payment.approve "
        "rule.write member.write org.write report.export audit.read opportunity.write payroll.approve "
        "period.approve payroll.read document.import delegation.write lab.commercial",
        "administracion": _COMMON + _READ.replace("ledger.read ", "") + "party.write document.import document.review "
        "bill.write invoice.write project.write opportunity.write expense.write lab.write lab.commercial org.write "
        "report.export",
        "contabilidad": _COMMON + _READ + "party.write document.import document.review bill.write bill.post "
        "invoice.write invoice.post expense.write expense.approve bank.import bank.match ledger.write ledger.reverse "
        "period.close period.reopen tax.write tax.verify report.export audit.read rule.write equipment.write "
        "stock.write project.write lab.allocate payroll.read payroll.post org.write",
        "tesoreria": _COMMON + "bill.read invoice.read bank.read bank.import bank.match payment.read payment.prepare "
        "payment.execute bank_account.change expense.read expense.write report.export project.read project.all",
        "direccion_proyecto": _COMMON + "project.read project.write claim.approve lab.read document.import "
        "document.review bill.read bill.write expense.read expense.write expense.approve",
        "laboratorio": _COMMON + "lab.read lab.write stock.read stock.write equipment.read document.import "
        "expense.read expense.write",
        "calidad": _COMMON + "lab.read lab.write lab.release stock.read equipment.read equipment.write document.import",
        "talento_humano": _COMMON + "party.write payroll.read payroll.write payroll.export document.import",
        "auditoria": _COMMON + _READ + "audit.read report.export payroll.read",
        "tecnico": "task.read org.write member.write backup.run",
    }.items()
}
ALL_CAPS = frozenset().union(*ROLE_CAPS.values())


def capabilities(membership) -> set[str]:
    if membership is None or not membership.active:
        return set()
    caps = set()
    for role in membership.roles:
        caps |= ROLE_CAPS.get(role, frozenset())
    for grant in membership.grants.all():
        (caps.add if grant.allow else caps.discard)(grant.capability)
    caps |= {d.capability for d in active_delegations(membership)}
    return caps - {"backup.run"} if settings.DEMO else caps  # copies hold every visitor's company


def active_delegations(membership):
    today = date.today()
    return [
        d
        for d in membership.received.filter(revoked=False, start__lte=today, end__gte=today).select_related("giver")
        if d.giver.active
    ]


def can(membership, cap, amount=None) -> bool:
    if membership is None or not membership.active or (settings.DEMO and cap == "backup.run"):
        return False
    grant = next((g for g in membership.grants.all() if g.capability == cap), None)
    if grant is not None:
        if not grant.allow:
            return False
        if amount is None or grant.max_amount is None or amount <= grant.max_amount:
            return True
    elif any(cap in ROLE_CAPS.get(r, ()) for r in membership.roles):
        return True
    return any(
        d.capability == cap and (amount is None or d.max_amount is None or amount <= d.max_amount)
        for d in active_delegations(membership)
    )


def require(membership, cap, amount=None):
    if not can(membership, cap, amount):
        raise Forbidden()


def delegated_from(membership, cap) -> set[int]:
    """Users on whose behalf this person may act: a delegation never lets them approve their own giver's work."""
    return {d.giver.user_id for d in active_delegations(membership) if d.capability == cap}


def approvers(org, cap, exclude_users=()):
    members = org.memberships.filter(active=True).exclude(user_id__in=[u for u in exclude_users if u])
    return [m for m in members if can(m, cap)]
