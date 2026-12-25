"""Shared fixtures. Every test runs on a temporary data folder and never opens a network connection."""

import json
import os
import socket
import tempfile
import uuid
from pathlib import Path

# Before Django settings load, and one folder per worker: settings freeze these paths.
os.environ["CAUCE_DATA_DIR"] = tempfile.mkdtemp(prefix="cauce-tests-")
os.environ["DJANGO_SETTINGS_MODULE"] = "cauce.settings"

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {s["id"]: s for s in json.loads((ROOT / "spec" / "escenarios.json").read_text("utf-8"))}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Anything outside this computer fails the test."""
    real = socket.socket.connect

    def guarded(self, address):
        host = address[0] if isinstance(address, tuple) else "local"
        if host not in ("127.0.0.1", "::1", "localhost", "local"):
            raise AssertionError(f"Outside connection attempted: {host}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture(autouse=True)
def fresh_simulator():
    from integrations import ADAPTERS

    ADAPTERS["simulator"].reset()


class Api:
    """Speaks HTTP to the app as one person of one company, like the web interface does."""

    def __init__(self, client, org, persona=None):
        self.client, self.org, self.persona = client, org, persona
        self.base = f"/api/v1/organizations/{org}/"

    def _switch(self):
        if self.persona:
            session = self.client.session
            session["persona"] = str(self.persona)
            session.save()

    def raw(self, method, path, body=None, **headers):
        self._switch()
        call = getattr(self.client, method)
        if method in ("get", "delete"):
            return call(self.base + path, headers=headers)
        return call(self.base + path, json.dumps(body or {}, default=str), "application/json", headers=headers)

    def get(self, path, status=200):
        r = self.raw("get", path)
        assert r.status_code == status, r.content[:600]
        return r.json()

    def list(self, resource, **params):
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return self.get(f"{resource}?page_size=200&{query}")["results"]

    def new(self, resource, status=201, **body):
        r = self.raw("post", resource, body)
        assert r.status_code == status, r.content[:600]
        return r.json()

    def edit(self, resource, pk, expect=200, **body):
        version = self.get(f"{resource}/{pk}")["version"]
        r = self.raw("patch", f"{resource}/{pk}", body, **{"If-Match": str(version)})
        assert r.status_code == expect, r.content[:600]
        return r.json()

    def do(self, path, body=None, status=200, on=None, key=None, version=None):
        """Run a command. `on` is the resource whose version was reviewed."""
        headers = {"Idempotency-Key": key or uuid.uuid4().hex}
        if (
            on is None
            and len(parts := path.split("/")) >= 2
            and len(parts[1]) == 36
            and parts[0] not in ("tasks", "alerts")
        ):
            on = {"payment-intents": "payments"}.get(parts[0], parts[0])
            pk = parts[1]
        elif on:
            pk = next(p for p in path.split("/") if len(p) == 36)
        if on:
            headers["If-Match"] = str(version or self.get(f"{on}/{pk}")["version"])
        r = self.raw("post", path, body, **headers)
        assert status is None or r.status_code == status, (r.status_code, r.content[:900])
        return r.json()

    def upload(self, path, name, content, status=200, **data):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self._switch()
        r = self.client.post(self.base + path, {"file": SimpleUploadedFile(name, content), **data})
        assert r.status_code == status, r.content[:600]
        return r.json()

    def attach(self, resource, pk, purpose="support", name="soporte.png"):
        png = b"\x89PNG\r\n\x1a\n" + uuid.uuid4().bytes
        return self.upload(f"attachments/{resource}/{pk}", name, png, purpose=purpose)


@pytest.fixture
def owner(db):
    from core.models import User

    user = User(username="duena", display_name="Dueña", is_superuser=True)
    user.set_password("una-frase-larga-7")
    user.save()
    return user


@pytest.fixture
def client(owner):
    from django.test import Client

    c = Client()
    c.force_login(owner)
    import time

    s = c.session
    s["reauth_at"] = time.time()
    s.save()
    return c


@pytest.fixture
def practice(owner):
    from modules.work.practice import open_practice

    return open_practice(owner)


@pytest.fixture
def who(client, practice):
    """who("diana") is the API as Diana."""
    from core.models import Membership

    people = {
        m.user.username.split("-")[-1]: m.pk for m in Membership.objects.filter(org=practice).select_related("user")
    }

    def as_(key):
        return Api(client, practice.pk, people[key])

    return as_


@pytest.fixture
def real(client, owner):
    """A real, empty company owned by the same person."""
    r = client.post(
        "/api/v1/organizations",
        json.dumps(
            {
                "mode": "real",
                "name": "Empresa Uno",
                "nit": "900111222",
                "municipality": "Valle Verde",
                "lines": ["hydraulic", "lab"],
            }
        ),
        "application/json",
    )
    assert r.status_code == 201, r.content
    return Api(client, r.json()["id"])


@pytest.fixture
def drain():
    from core.jobs import drain

    return drain


@pytest.fixture
def scenario():
    return SCENARIOS.__getitem__


def balance(org, semantic, **dims):
    """Debits minus credits of one account, computed straight from the lines."""
    from decimal import Decimal

    from modules.ledger.models import JournalLine

    rows = JournalLine.objects.filter(org=org, account__semantic=semantic, **dims)
    return sum((x.debit - x.credit for x in rows), Decimal(0))


def pytest_configure():
    from django.conf import settings

    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # fast, tests only


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_setupnodes(config, specs):
    """Workers must not inherit these, or they would load settings with this process's folder."""
    os.environ.pop("DJANGO_SETTINGS_MODULE")


@pytest.fixture(autouse=True, scope="session")
def never_the_real_folder():
    from django.conf import settings

    assert str(settings.DATA_DIR) == os.environ["CAUCE_DATA_DIR"]
