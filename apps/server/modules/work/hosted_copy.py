"""Daily copy of the hosted service: one encrypted file with every table, kept away from the database provider.

The server only knows the public key, so whoever gets into it cannot open past copies. The private one never goes there."""

import json
import logging
import os
import tempfile
import urllib.error
import urllib.request
import zipfile
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode

from core.errors import DomainError, NotFound
from core.models import AuditEvent, Organization, audit
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.apps import apps
from django.conf import settings
from django.core.management.color import no_style
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import backup

MAGIC = b"CAUCEWEB1\n"
OPERATION = "copy.hosted"
EVERY = timedelta(hours=20)  # daily, with room for a cron that arrives early
KEEP, KEEP_BYTES = 14, 800 * 1024 * 1024  # the free store holds 1 GB
SKIP = {"django_migrations", "django_session"}  # the target has its own, and open sessions are not worth keeping
STORE = "https://vercel.com/api/blob"


def _tables(cursor):
    return sorted(
        t.name for t in connection.introspection.get_table_list(cursor) if t.type == "t" and t.name not in SKIP
    )


def _names(names):
    return ", ".join(connection.ops.quote_name(n) for n in names)


def _dump(target: Path):
    with connection.cursor() as c, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        rows = {}
        for table in _tables(c):
            columns = [d.name for d in connection.introspection.get_table_description(c, table)]
            query = f"COPY {_names([table])} ({_names(columns)}) TO STDOUT"
            z.writestr(f"{table}.json", json.dumps(columns))
            with z.open(f"{table}.copy", "w", force_zip64=True) as out, c.copy(query) as data:
                for block in data:
                    out.write(block)
            rows[table] = c.rowcount
        manifest = {
            "version": settings.VERSION,
            "created": timezone.now().isoformat(),
            "migrations": backup.migrations(),
            "rows": rows,
            "facts": backup._facts(c),
        }
        z.writestr("manifest.json", json.dumps(manifest))


def _shared(secret: bytes, one_time: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=48, salt=one_time, info=MAGIC).derive(secret)


def seal(source: Path, target: Path, public: str):
    once = X25519PrivateKey.generate()
    mine = once.public_key().public_bytes_raw()
    secret = once.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(public)))
    backup._encrypt(source, target, _shared(secret, mine), head=MAGIC + mine)


def unseal(source: Path, target: Path, private: str):
    with source.open("rb") as f:
        head = f.read(len(MAGIC) + 32)
    if not head.startswith(MAGIC):
        raise DomainError("not_a_backup", "Este archivo no es una copia del servicio en internet.")
    one_time = head[len(MAGIC) :]
    secret = X25519PrivateKey.from_private_bytes(bytes.fromhex(private)).exchange(
        X25519PublicKey.from_public_bytes(one_time)
    )
    backup._decrypt(source, target, _shared(secret, one_time), skip=len(head))


class Store:
    """The four calls we need from Vercel Blob, as its own SDK makes them."""

    def __init__(self, token):
        self.headers = {
            "Authorization": f"Bearer {token}",
            "x-vercel-blob-store-id": token.split("_")[3],
            "x-api-version": "13",
        }

    def _call(self, path, method="GET", data=None, **headers):
        request = urllib.request.Request(STORE + path, data, {**self.headers, **headers}, method=method)  # noqa: S310
        with urllib.request.urlopen(request, timeout=120) as r:  # noqa: S310 - fixed https address
            return json.loads(r.read() or b"null")

    def put(self, name, path: Path):
        with path.open("rb") as f:
            headers = {
                "x-vercel-blob-access": "private",
                "x-add-random-suffix": "0",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(path.stat().st_size),
            }
            self._call("/?" + urlencode({"pathname": name}), "PUT", f, **headers)

    def all(self):
        rows = self._call("/?" + urlencode({"prefix": "copias/", "limit": 1000}))["blobs"]
        return sorted(rows, key=lambda b: b["pathname"], reverse=True)

    def delete(self, urls):
        self._call("/delete", "POST", json.dumps({"urls": urls}).encode(), **{"Content-Type": "application/json"})


def extra(rows):
    """Copies to delete, newest first: past the count or the space we allow. The last two always stay."""
    out, total = [], 0
    for i, row in enumerate(rows):
        total += row["size"]
        if i >= 2 and (i >= KEEP or total > KEEP_BYTES):
            out.append(row["url"])
    return out


def _last():
    return AuditEvent.objects.filter(operation=OPERATION, org=None).order_by("-at").first()


def run(store) -> AuditEvent | None:
    """Makes the copy if the last one is old. The whole of it sees the database at one instant."""
    # shortcut: the zip and its encrypted twin share the 512 MB of /tmp; stream them when a copy passes 200 MB.
    with tempfile.TemporaryDirectory(dir=settings.DATA_DIR / "tmp") as tmp, transaction.atomic():
        with connection.cursor() as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            c.execute("SELECT pg_try_advisory_xact_lock(216)")
            alone = c.fetchone()[0]
        last = _last()
        if not alone or (last and timezone.now() - last.at < EVERY):
            return last
        plain, sealed = Path(tmp) / "copy.zip", Path(tmp) / "copy.sealed"
        _dump(plain)
        seal(plain, sealed, settings.HOSTED_COPY_KEY)
        name, size = f"copias/{timezone.now():%Y%m%d-%H%M%S}.cauceweb", sealed.stat().st_size
        store.put(name, sealed)
        rows = store.all()
        if not any(r["pathname"] == name and r["size"] == size for r in rows):
            raise OSError("The stored copy does not match the one sent")
        if old := extra(rows):
            store.delete(old)
        audit(OPERATION, size=size, kept=len(rows) - len(old))
        return _last()


class HostedCopyView(APIView):
    """Called every day by the host, and later by a watcher that warns if there is no recent copy.
    Open to anyone: it only tells when the last copy was made, and does nothing if that one is recent."""

    permission_classes = [AllowAny]

    def get(self, request):
        if not settings.DEMO:
            raise NotFound()
        failed = DomainError("copy_failed", "No hay una copia reciente del servicio.", status=503, retryable=True)
        token = os.environ.get("BLOB_READ_WRITE_TOKEN")
        if not (settings.HOSTED_COPY_KEY and token):
            raise failed
        try:
            last = run(Store(token))
        except (OSError, urllib.error.URLError) as exc:
            detail = exc.read()[:300] if isinstance(exc, urllib.error.HTTPError) else ""
            logging.getLogger("cauce").error("hosted copy failed: %s %s", exc, detail)
            raise failed from exc
        if last is None:
            raise failed
        return Response({"at": last.at})


def check(source: Path, private: str, work: Path) -> dict:
    unseal(source, work / "copy.zip", private)
    with zipfile.ZipFile(work / "copy.zip") as z:
        if bad := z.testzip():
            raise DomainError("bad_backup", f"La copia está dañada: {bad}")
        return json.loads(z.read("manifest.json"))


def restore(source: Path, private: str) -> dict:
    """Into a new database that already has the tables. All or nothing."""
    if Organization.objects.exists():
        raise DomainError("not_empty", "Solo se restaura sobre una base vacía.")
    with tempfile.TemporaryDirectory(dir=settings.DATA_DIR / "tmp") as tmp:
        manifest = check(source, private, Path(tmp))
        if manifest["migrations"] != backup.migrations():
            raise DomainError("other_version", f"Usa el código de Cauce con el que se hizo: {manifest['version']}.")
        with zipfile.ZipFile(Path(tmp) / "copy.zip") as z, transaction.atomic(), connection.cursor() as c:
            tables = _tables(c)
            if set(tables) != set(manifest["rows"]):
                raise DomainError("other_version", "Las tablas de la copia no son las de esta base.")
            c.execute(f"TRUNCATE {_names([*tables, 'django_session'])}")
            for table in tables:
                query = f"COPY {_names([table])} ({_names(json.loads(z.read(f'{table}.json')))}) FROM STDIN"
                with z.open(f"{table}.copy") as data, c.copy(query) as into:
                    while block := data.read(1 << 20):
                        into.write(block)
                if c.rowcount != manifest["rows"][table]:
                    raise DomainError("bad_backup", f"Faltan filas en {table}.")
            for query in connection.ops.sequence_reset_sql(no_style(), apps.get_models(include_auto_created=True)):
                c.execute(query)
            if backup._facts(c) != manifest["facts"]:
                raise DomainError("bad_backup", "Los conteos o saldos de la copia no coinciden.")
    return manifest
