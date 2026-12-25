"""Writes THIRD_PARTY_NOTICES.md from what is actually installed and shipped."""

import importlib.metadata as md
import json
import re
from pathlib import Path

root = Path(__file__).resolve().parents[1]
DEV = {"pytest", "pytest-django", "pytest-xdist", "hypothesis", "ruff", "pyinstaller", "pip-audit", "pip-licenses"}


def closure(names):
    seen, todo = {}, [n for n in names]
    while todo:
        name = re.split(r"[ ;\[<>=!~(]", todo.pop())[0].lower().replace("_", "-")
        if not name or name in seen:
            continue
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        seen[name] = dist
        todo += [r for r in dist.requires or [] if "extra ==" not in r]
    return seen


def license_of(dist):
    m = dist.metadata
    trove = [c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
    text = (
        m.get("License-Expression")
        or ", ".join(t for t in trove if t != "OSI Approved")
        or (m.get("License") or "").split("\n")[0]
    )
    return text or "Ver el paquete"


import tomllib  # noqa: E402

project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
lines = [
    "# Avisos de terceros",
    "",
    "Generado con `scripts/avisos.py`. Incluye lo que viaja en el paquete de escritorio.",
    "",
    "## Python",
    "",
]
python = closure(project["dependencies"] + project["optional-dependencies"]["server"])
lines += [f"- {d.metadata['Name']} {d.version}: {license_of(d)}" for _, d in sorted(python.items())]
lines += [
    "- Python 3.13: PSF-2.0",
    "- Tcl/Tk: licencia Tcl/Tk",
    "- PyInstaller (cargador incluido en el ejecutable): GPL-2.0 con excepción que permite distribuir el resultado",
    "",
    "## Interfaz web",
    "",
]
lock = json.loads((root / "apps/web/package-lock.json").read_text())["packages"]
lines += [
    f"- {k.split('node_modules/')[-1]} {v['version']}: {v.get('license', 'Ver el paquete')}"
    for k, v in sorted(lock.items())
    if k and not v.get("dev") and not v.get("optional")
]
lines += ["", "La tipografía Inter se distribuye con la licencia SIL Open Font License 1.1."]
(root / "THIRD_PARTY_NOTICES.md").write_text("\n".join(lines) + "\n")
