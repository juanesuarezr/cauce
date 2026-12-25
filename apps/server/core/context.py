"""Request-scoped actor and organization, also used by background jobs."""

import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Ctx:
    correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    org: Any = None
    user: Any = None
    membership: Any = None
    origin: str = "sistema"


_ctx: ContextVar[Ctx | None] = ContextVar("cauce_ctx", default=None)


def current() -> Ctx:
    ctx = _ctx.get()
    if ctx is None:
        ctx = Ctx()
        _ctx.set(ctx)
    return ctx


@contextmanager
def acting(**kwargs):
    token = _ctx.set(Ctx(**kwargs))
    try:
        yield _ctx.get()
    finally:
        _ctx.reset(token)
