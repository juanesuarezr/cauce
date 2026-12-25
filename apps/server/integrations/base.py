from dataclasses import dataclass, field


class NoAnswer(Exception):
    """The request may have been accepted. Only a status query can tell."""


@dataclass
class Adapter:
    """Contract shared by every channel. Methods a provider lacks raise NotImplementedError and are not listed."""

    name: str = ""
    provider: str = ""
    mode: str = "manual"  # manual | file | api | simulated
    capabilities: list[str] = field(default_factory=list)
    requirements: str = ""
    formats: str = ""
    limitations: str = ""
    last_tested: str = "Sin prueba con un proveedor real"

    def send(self, key: str, operation: str, payload: dict) -> dict:
        raise NotImplementedError

    def status(self, key: str) -> dict:
        raise NotImplementedError

    def describe(self):
        return {
            k: getattr(self, k)
            for k in (
                "name",
                "provider",
                "mode",
                "capabilities",
                "requirements",
                "formats",
                "limitations",
                "last_tested",
            )
        }


def registry(adapters):
    return [a.describe() for a in adapters.values()]
