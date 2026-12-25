"""Checks the coverage matrix of the 215 tasks against the code. CI fails with a missing ID, route, test or false state."""

import json
import re
from collections import Counter
from pathlib import Path

root = Path(__file__).resolve().parents[1]
STATES = {"pending", "partial", "implemented", "verified", "external_validation_required"}
DETECTS = "tests/test_tasks.py::test_task_notices_and_clears["

rows = json.loads((root / "spec/cobertura.json").read_text("utf-8"))
tasks = {t["id"]: t for t in json.loads((root / "spec/tareas.json").read_text("utf-8"))}
catalog = {
    x.split("|")[0]: x.split("|") for x in (root / "spec/catalogo.txt").read_text("utf-8").splitlines() if x[0] != "#"
}
contract = json.loads((root / "packages/contracts/openapi.json").read_text("utf-8"))["paths"]
commands = {
    f"{method.upper()} {re.sub(r'^/api/v1/(organizations/{org_id}/)?', '', path)}"
    for path, ops in contract.items()
    for method in ops
}
code = "\n".join(p.read_text("utf-8") for p in (root / "apps/server/modules").rglob("*.py"))
events = set(re.findall(r'emit\(\s*"([a-z_.]+)"', code))
screens = set(re.findall(r'path: "([^"]+)"', (root / "apps/web/src/routes.tsx").read_text("utf-8")))
resources = set(re.findall(r'Resource\(\s*"([a-z-]+)"', code))
reports = {f"/informes/{k}" for k in re.findall(r'@report\(\s*"([a-z_]+)"', code)}
guides = {p.stem for p in (root / "content/help/es-CO").glob("*.json")}
tests = {
    f"{p.relative_to(root).as_posix()}::{name}"
    for p in (root / "tests").glob("test_*.py")
    for name in re.findall(r"^def (test_\w+)", p.read_text("utf-8"), re.M)
}

problems = []


def check(ok, row, what):
    if not ok:
        problems.append(f"{row}: {what}")


ids = [r["id"] for r in rows]
check(
    ids == sorted(tasks),
    "Matriz",
    f"faltan o se repiten: {sorted((Counter(ids) - Counter([*tasks])) + (Counter([*tasks]) - Counter(ids)))}",
)
for r in rows:
    line = catalog[r["id"]]
    business = [t for t in r["tests"] if not t.startswith(DETECTS)]
    check(r["state"] in STATES, r["id"], f"estado {r['state']}")
    check(
        r["mode"] == tasks[r["id"]]["mode"] and r["evidence"] == tasks[r["id"]]["evidence"],
        r["id"],
        "no coincide con el anexo",
    )
    check(r["use_case"] == line[1] and r["route"] == line[4], r["id"], "no coincide con el catálogo")
    check(
        (root / "apps/server/modules" / r["module"]).is_dir() or r["module"] == "core", r["id"], f"módulo {r['module']}"
    )
    check(
        r["route"] in screens | reports or r["route"].removeprefix("/r/") in resources,
        r["id"],
        f"pantalla {r['route']}",
    )
    check(r["guide"] in guides, r["id"], f"guía {r['guide']}")
    check(not r["event"] or r["event"] in events, r["id"], f"evento {r['event']}")
    for op in r["operations"]:
        generic = re.sub(r"attachments/[a-z-]+/", "attachments/{resource}/", op)
        check(op in commands or generic in commands, r["id"], f"operación {op}")
    for t in r["tests"]:
        check(t.split("[")[0] in tests, r["id"], f"prueba {t}")
    if r["state"] in ("implemented", "verified", "external_validation_required"):
        check(f"{DETECTS}{line[2]}]" in r["tests"] and r["operations"], r["id"], "sin prueba de detección u operación")
    if r["state"] == "verified":
        check(bool(business), r["id"], "«verified» exige una prueba de la operación")
        check(r["mode"] != "E", r["id"], "una actuación externa necesita validación externa")
    else:
        check(bool(r["note"]), r["id"], "falta explicar qué queda pendiente")

if problems:
    raise SystemExit("\n".join(problems))
for area in ("General", "Consultoría", "Laboratorio"):
    n = Counter(r["state"] for r in rows if tasks[r["id"]]["area"] == area)
    print(f"{area}: " + ", ".join(f"{k} {v}" for k, v in sorted(n.items())))
