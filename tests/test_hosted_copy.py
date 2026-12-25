"""The daily copy of the hosted service: closed, complete and restorable. The dump itself only exists on PostgreSQL."""

import shutil
from datetime import timedelta

import pytest
from core.errors import DomainError
from core.models import AuditEvent, Organization, User
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.utils import timezone
from modules.files.models import FileContent
from modules.ledger.models import JournalLine
from modules.work import hosted_copy

URL = "/api/v1/session/demo/copy"
postgres = pytest.mark.skipif("connection.vendor != 'postgresql'", reason="COPY is PostgreSQL only")


class Folder:
    """Stands for the remote store."""

    def __init__(self, path):
        self.path, self.deleted = path, []

    def put(self, name, path):
        shutil.copy(path, self.path / name.split("/")[-1])

    def all(self):
        rows = [{"pathname": f"copias/{f.name}", "size": f.stat().st_size, "url": str(f)} for f in self.path.iterdir()]
        return sorted(rows, key=lambda r: r["pathname"], reverse=True)

    def delete(self, urls):
        self.deleted += urls


@pytest.fixture
def keys(settings, tmp_path, capsys, monkeypatch):
    call_command("copia_web", "llave", tmp_path / "llave")
    settings.HOSTED_COPY_KEY = capsys.readouterr().out.strip()
    settings.DEMO = True
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_tienda_clave")
    with pytest.raises(FileExistsError):
        call_command("copia_web", "llave", tmp_path / "llave")
    return (tmp_path / "llave").read_text().strip()


def test_only_the_private_key_opens_a_copy(keys, settings, tmp_path):
    plain, sealed, out = (tmp_path / n for n in ("a", "b", "c"))
    plain.write_bytes(b"dato privado" * 1000)
    hosted_copy.seal(plain, sealed, settings.HOSTED_COPY_KEY)
    assert b"dato privado" not in sealed.read_bytes()
    hosted_copy.unseal(sealed, out, keys)
    assert out.read_bytes() == plain.read_bytes()
    with pytest.raises(DomainError):
        hosted_copy.unseal(sealed, out, "11" * 32)
    cut = tmp_path / "d"
    cut.write_bytes(sealed.read_bytes()[:-1])
    with pytest.raises(Exception):  # noqa: B017 - any refusal is right, silence is not
        hosted_copy.unseal(cut, out, keys)


def test_old_copies_leave_by_count_and_by_space():
    rows = [{"url": str(i), "size": 1} for i in range(20)]
    assert hosted_copy.extra(rows) == [str(i) for i in range(14, 20)]
    big = [{"url": str(i), "size": hosted_copy.KEEP_BYTES} for i in range(4)]
    assert hosted_copy.extra(big) == ["2", "3"]


@pytest.mark.django_db
def test_the_door_exists_only_on_the_hosted_service_and_says_when_it_fails(settings):
    assert Client().get(URL).status_code == 404
    settings.DEMO = True
    assert Client().get(URL).status_code == 503  # nothing configured is a failure, not a quiet success


@postgres
@pytest.mark.django_db(transaction=True)
def test_a_copy_brings_back_the_whole_service(keys, settings, tmp_path, monkeypatch):
    assert Client().post("/api/v1/session/demo").status_code == 201
    store = Folder(tmp_path / "store")
    store.path.mkdir()
    monkeypatch.setattr(hosted_copy, "Store", lambda token: store)
    ask = lambda: Client().get(URL)  # noqa: E731
    first = ask()
    assert first.status_code == 200, first.content
    assert ask().json() == first.json() and len(store.all()) == 1  # asking again does nothing
    with connection.cursor() as c:
        c.execute(
            "UPDATE core_auditevent SET at = %s WHERE operation = 'copy.hosted'", [timezone.now() - timedelta(days=1)]
        )
    assert ask().status_code == 200 and len(store.all()) >= 1

    count = lambda: [m.objects.count() for m in (Organization, User, JournalLine, FileContent)]  # noqa: E731
    before, files = count(), [bytes(f.content) for f in FileContent.objects.order_by("pk")]
    assert all(before[:3])
    copy = tmp_path / "copy.cauceweb"
    shutil.copy(store.all()[0]["url"], copy)
    with pytest.raises(DomainError):
        hosted_copy.restore(copy, keys)  # never over living companies
    with connection.cursor() as c:
        c.execute(f"TRUNCATE {hosted_copy._names(hosted_copy._tables(c))}")
    hosted_copy.restore(copy, keys)
    assert count() == before and [bytes(f.content) for f in FileContent.objects.order_by("pk")] == files
    assert User.objects.create(username="nueva").pk  # numbering continues instead of colliding
    assert Client().post("/api/v1/session/demo").status_code == 201


@postgres
@pytest.mark.django_db(transaction=True)
def test_a_store_that_fails_is_reported_and_leaves_no_record(keys, tmp_path, monkeypatch):
    class Broken(Folder):
        def put(self, name, path):
            raise OSError("no store")

    monkeypatch.setattr(hosted_copy, "Store", lambda token: Broken(tmp_path))
    assert Client().get(URL).status_code == 503
    assert not AuditEvent.objects.filter(operation="copy.hosted").exists()
