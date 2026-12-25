"""Practice-only provider with its own memory, so lost answers and repeated notices can be rehearsed."""

import json

from django.conf import settings

from .base import Adapter, NoAnswer


class Simulator(Adapter):
    def __init__(self):
        super().__init__(
            name="simulator",
            provider="Simulador de práctica",
            mode="simulated",
            capabilities=["enviar", "consultar estado", "notificar"],
            requirements="Solo existe en el espacio de práctica.",
            formats="Interno",
            limitations="Nada de lo que hace tiene validez fiscal ni bancaria.",
            last_tested="Prueba automática en cada compilación",
        )

    @property
    def _path(self):
        return settings.DATA_DIR / "tmp" / "simulator.json"

    def _load(self):
        return json.loads(self._path.read_text()) if self._path.exists() else {}

    def send(self, key, operation, payload):
        """Same key, same effect. `scenario` lets a learner choose what the provider does."""
        data = self._load()
        accepted = data.get(key) or {
            "state": "rejected" if payload.get("scenario") == "reject" else "confirmed",
            "id": f"SIM-{len(data) + 1:05d}",
        }
        data[key] = accepted
        self._path.write_text(json.dumps(data))
        if payload.get("scenario") == "timeout":
            raise NoAnswer
        return accepted

    def status(self, key):
        return self._load().get(key, {"state": "not_found"})

    def reset(self):
        self._path.unlink(missing_ok=True)
