"""The 215 task definitions: source rows from spec/tareas.json plus how Cauce checks each one."""

import json
from dataclasses import dataclass
from functools import cache

from cauce.paths import RESOURCES

VERSION = "1"
AREA_LINES = {"Consultoría": {"hydraulic", "environmental", "supervision", "other"}, "Laboratorio": {"lab"}}
ROLE_WORDS = [  # first word found in the source text decides who sees the task first
    ("tesorer", "tesoreria"),
    ("nómina", "talento_humano"),
    ("talento", "talento_humano"),
    ("laborator", "laboratorio"),
    ("campo", "laboratorio"),
    ("almac", "laboratorio"),
    ("calidad", "calidad"),
    ("técnic", "calidad"),
    ("director", "direccion_proyecto"),
    ("proyect", "direccion_proyecto"),
    ("contad", "contabilidad"),
    ("contab", "contabilidad"),
    ("costos", "contabilidad"),
    ("gerencia", "gerencia"),
    ("represent", "gerencia"),
]


@dataclass(frozen=True)
class Definition:
    id: str
    title: str
    check: str
    gate: str
    route: str
    area: str
    group: str
    trigger: str
    kind: str
    mode: str
    roles: str
    why: str
    evidence: str
    reference: str

    @property
    def cadence(self):
        t = self.trigger.lower()
        for word, cadence in (
            ("anual", "year"),
            ("semestral", "half"),
            ("trimestral", "quarter"),
            ("mensual", "month"),
            ("cierre", "month"),
            ("nómina", "month"),
            ("periodo", "month"),
            ("municipio", "month"),
            ("semanal", "week"),
            ("diaria", "week"),
            ("al iniciar", "once"),
        ):
            if word in t:
                return cadence
        return "open"

    @property
    def role(self):
        text = self.roles.lower()
        found = [(text.find(w), r) for w, r in ROLE_WORDS if w in text]
        return min(found)[1] if found else "administracion"

    @property
    def guide(self):
        return self.group[:2]


@cache
def definitions() -> dict[str, Definition]:
    source = {r["id"]: r for r in json.loads((RESOURCES / "spec" / "tareas.json").read_text("utf-8"))}
    out = {}
    for line in (RESOURCES / "spec" / "catalogo.txt").read_text("utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        id_, title, check, gate, route = line.split("|")
        r = source[id_]
        out[id_] = Definition(
            id_,
            title,
            check,
            gate,
            route,
            r["area"],
            r["group"],
            r["trigger"],
            r["kind"],
            r["mode"],
            r["roles"],
            r["action"],
            r["evidence"],
            r["reference"],
        )
    if out.keys() != source.keys():
        raise ValueError(f"Catalog mismatch: {sorted(source.keys() ^ out.keys())}")
    return out


def applicability(org, d: Definition) -> str:
    """yes | no | unknown. 'unknown' asks the person to confirm instead of nagging with a task."""
    from modules.compliance.models import CorporateAct, Obligation
    from modules.payroll.models import Employee

    if d.area in AREA_LINES and org.lines and not AREA_LINES[d.area] & set(org.lines):
        return "no"
    kind, _, arg = d.gate.partition(":")
    if kind == "f":
        key, _, wanted = arg.partition("=")
        value = org.fiscal(key)
        return "unknown" if value == "unknown" else "yes" if value == (wanted or "yes") else "no"
    if kind == "emp":
        return "yes" if Employee.objects.filter(org=org).exists() else "no"
    if kind == "act":
        return "yes" if CorporateAct.objects.filter(org=org, kind=arg).exists() else "unknown"
    if kind == "ob":
        rows = Obligation.objects.filter(org=org, kind__in=d.check.partition(":")[2].split(","))
        if not rows.exists():
            return "unknown"
        return "no" if not rows.exclude(status="not_applicable").exists() else "yes"
    return "yes"
