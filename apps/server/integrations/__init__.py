"""External channels. Every adapter declares what it can really do; none is called while a transaction is open."""

from .base import Adapter, NoAnswer, registry
from .manual import ManualChannel
from .simulator import Simulator

ADAPTERS = {a.name: a for a in (ManualChannel(), Simulator())}

__all__ = ["ADAPTERS", "Adapter", "NoAnswer", "registry"]
