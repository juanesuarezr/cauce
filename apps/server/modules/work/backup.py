"""Encrypted, verifiable backups and restores that never touch current data until every check passes."""

import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from core.errors import Conflict, DomainError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from django.conf import settings
from django.db import connection, connections
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone

MAGIC = b"CAUCE1\n"
CHUNK = 4 * 1024 * 1024
STATE = "backups.json"
AUTOMATIC = "Automática"
COUNTS = [
    "core_organization",
    "core_user",
    "files_storedfile",
    "files_document",
    "finance_bill",
    "finance_invoice",
    "ledger_journalentry",
    "ledger_journalline",
    "lab_serviceorder",
    "projects_project",
    "core_auditevent",
]


def folder() -> Path:
    path = settings.DATA_DIR / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _state():
    f = settings.DATA_DIR / "config" / STATE
    return json.loads(f.read_text()) if f.exists() else {"copies": [], "paused": False}


def _save_state(state):
    f = settings.DATA_DIR / "config" / STATE
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, default=str))
    os.replace(tmp, f)


def last_backup():
    good = [c for c in _state()["copies"] if c.get("verified")]
    return {**good[-1], "at": datetime.fromisoformat(good[-1]["at"])} if good else None


def planned() -> dict | None:
    return _state().get("schedule")


def outputs_paused() -> bool:
    return bool(_state().get("paused"))


def resume_outputs():
    _save_state({**_state(), "paused": False})


def migrations():
    return sorted(f"{a}.{n}" for a, n in MigrationLoader(connection).applied_migrations)


def _is_sqlite():
    return connection.vendor == "sqlite"


def _dump_database(target: Path) -> str:
    if _is_sqlite():
        # The engine's own online copy: consistent even while the app writes.
        source = sqlite3.connect(str(settings.DATABASES["default"]["NAME"]))
        out = sqlite3.connect(target / "database.sqlite3")
        with out:
            source.backup(out)
        out.execute("PRAGMA journal_mode=DELETE")
        out.close()
        source.close()
        return "database.sqlite3"
    _postgres("pg_dump", "-Fc", "-f", str(target / "database.pgdump"))
    return "database.pgdump"


def _facts(cursor) -> dict:
    out = {}
    for table in COUNTS:
        cursor.execute(f"SELECT COUNT(*) FROM {table}")  # noqa: S608 - fixed list above
        out[table] = cursor.fetchone()[0]
    cursor.execute("SELECT COALESCE(SUM(debit), 0), COALESCE(SUM(credit), 0) FROM ledger_journalline")
    debit, credit = cursor.fetchone()
    out["debit"], out["credit"] = str(debit), str(credit)
    return out


def _hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _key(password: str | bytes, salt: bytes) -> bytes:
    if isinstance(password, bytes):  # salt and key already derived, for the automatic copy
        return password[16:]
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())


def _encrypt(source: Path, target: Path, password: str | bytes, head: bytes = b""):
    salt, prefix = password[:16] if isinstance(password, bytes) else os.urandom(16), os.urandom(8)
    aes = AESGCM(_key(password, salt))
    size = source.stat().st_size
    with source.open("rb") as src, target.open("wb") as out:
        out.write(head + MAGIC + salt + prefix)
        n, left = 0, size
        while True:
            block = src.read(CHUNK)
            left -= len(block)
            last = left <= 0
            # Position and end mark are authenticated: blocks cannot be reordered, dropped or cut.
            sealed = aes.encrypt(prefix + n.to_bytes(4, "big"), block, b"last" if last else b"more")
            out.write(len(sealed).to_bytes(4, "big") + sealed)
            n += 1
            if last:
                break


def _decrypt(source: Path, target: Path, password: str | bytes, skip: int = 0):
    with source.open("rb") as src, target.open("wb") as out:
        src.seek(skip)
        if src.read(len(MAGIC)) != MAGIC:
            raise DomainError(
                "not_a_backup",
                "Este archivo no es una copia de Cauce.",
                next_action="Elige un archivo que termine en .cauce",
            )
        salt, prefix = src.read(16), src.read(8)
        aes, n, ended = AESGCM(_key(password, salt)), 0, False
        while head := src.read(4):
            sealed = src.read(int.from_bytes(head, "big"))
            for mark in (b"more", b"last"):
                try:
                    out.write(aes.decrypt(prefix + n.to_bytes(4, "big"), sealed, mark))
                    ended = mark == b"last"
                    break
                except InvalidTag:
                    continue
            else:
                message = (
                    "La clave no abre esta copia, o el archivo está dañado."
                    if n == 0
                    else "La copia está dañada. No se cambió nada en tu empresa."
                )
                raise DomainError("bad_backup", message, next_action="Revisa la clave o elige otra copia.")
            n += 1
        if not ended:
            raise DomainError(
                "bad_backup",
                "La copia está incompleta. No se cambió nada en tu empresa.",
                next_action="Elige otra copia.",
            )


def schedule(days: int, password: str = "", target_dir: str = "") -> dict:
    """Copies made on their own. The passphrase is not stored: only its derived key, beside the data it protects,
    so it opens the copies only for someone who already has the data folder."""
    key = settings.DATA_DIR / "config" / "copia.key"
    if not days:
        key.unlink(missing_ok=True)
        _save_state({**_state(), "schedule": None})
        return {}
    first = create(password, target_dir, AUTOMATIC)
    salt = os.urandom(16)
    fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(salt + _key(password, salt))
    _save_state({**_state(), "schedule": {"days": days, "folder": target_dir}})
    return first


def run_due() -> dict | None:
    """Makes the automatic copy when its day comes, also after days with the computer off. Keeps the last eight."""
    state = _state()
    plan, key = state.get("schedule"), settings.DATA_DIR / "config" / "copia.key"
    if not plan or not key.exists():
        return None
    made = [c for c in state["copies"] if c.get("note") == AUTOMATIC]
    if made and timezone.now() - datetime.fromisoformat(made[-1]["at"]) < timedelta(days=plan["days"], minutes=-5):
        return None
    try:
        out = create(key.read_bytes(), plan["folder"], AUTOMATIC)
        plan = {k: v for k, v in plan.items() if k != "error"}
    except DomainError as exc:
        out, plan = None, {**plan, "error": exc.message}
    for old in made[:-7] if out else []:
        Path(old["path"]).unlink(missing_ok=True)
    gone = {c["path"] for c in made[:-7]} if out else set()
    state = _state()
    _save_state({**state, "schedule": plan, "copies": [c for c in state["copies"] if c["path"] not in gone]})
    return out


def create(password: str | bytes, target_dir: str = "", note="") -> dict:
    if len(password) < 10:
        raise DomainError(
            "weak_key",
            "La clave de la copia debe tener al menos 10 caracteres.",
            fields={"password": "Usa una frase larga que puedas recordar."},
        )
    where = Path(target_dir).expanduser() if target_dir else folder()
    if not where.is_dir() or not os.access(where, os.W_OK):
        raise DomainError(
            "bad_folder", "No se puede escribir en esa carpeta.", fields={"folder": "Elige otra carpeta."}
        )
    need = (
        3 * sum(f.stat().st_size for f in settings.DATA_DIR.rglob("*") if f.is_file() and "backups" not in f.parts)
        + 50_000_000
    )
    if shutil.disk_usage(where).free < need or shutil.disk_usage(settings.DATA_DIR).free < need:
        raise DomainError(
            "no_space",
            "No hay espacio suficiente para una copia completa.",
            next_action="Libera espacio o elige otro disco.",
        )
    with tempfile.TemporaryDirectory(dir=settings.DATA_DIR / "tmp") as tmp:
        work = Path(tmp)
        database = _dump_database(work)
        with connection.cursor() as cursor:
            facts = _sqlite_facts(work / database) if _is_sqlite() else _facts(cursor)
        files = {str(f.relative_to(settings.FILES_DIR)): _hash(f) for f in settings.FILES_DIR.rglob("*") if f.is_file()}
        manifest = {
            "app": "cauce",
            "version": settings.VERSION,
            "created": timezone.now().isoformat(),
            "engine": connection.vendor,
            "database": database,
            "database_sha256": _hash(work / database),
            "files": files,
            "facts": facts,
            "migrations": migrations(),
            "note": note,
        }
        plain = work / "copy.tar"
        with tarfile.open(plain, "w") as tar:
            data = json.dumps(manifest).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
            tar.add(work / database, database)
            for name in files:
                tar.add(settings.FILES_DIR / name, f"files/{name}")
        out = where / f"cauce-{datetime.now():%Y%m%d-%H%M%S-%f}.cauce"
        partial = out.with_suffix(".parcial")
        _encrypt(plain, partial, password)
        os.replace(partial, out)
    checked = verify(out, password)
    same_disk = os.stat(where).st_dev == os.stat(settings.DATA_DIR).st_dev
    row = {
        "at": timezone.now().isoformat(),
        "path": str(out),
        "size": out.stat().st_size,
        "verified": True,
        "same_disk": same_disk,
        "facts": checked["facts"],
        "note": note,
    }
    state = _state()
    _save_state({**state, "copies": [*state["copies"], row][-50:]})
    return row


def _sqlite_facts(path: Path) -> dict:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        bad = con.execute("PRAGMA integrity_check").fetchone()[0]
        if bad != "ok" or con.execute("PRAGMA foreign_key_check").fetchone():
            raise DomainError("bad_backup", "La base de datos de la copia está dañada.")
        return _facts(con.cursor())
    except sqlite3.DatabaseError as exc:
        raise DomainError("bad_backup", "La base de datos de la copia está dañada.") from exc
    finally:
        con.close()


def _open(source: Path, password: str, work: Path) -> dict:
    """Decrypt into a temporary place and check version, hashes, counts and balances."""
    _decrypt(source, work / "copy.tar", password)
    with tarfile.open(work / "copy.tar") as tar:
        tar.extractall(work / "content", filter="data")
    (work / "copy.tar").unlink()
    root = work / "content"
    manifest = json.loads((root / "manifest.json").read_text())
    if newer := sorted(set(manifest["migrations"]) - _known_migrations()):
        raise DomainError(
            "newer_backup",
            f"Esta copia se hizo con Cauce {manifest['version']}. Tienes la versión {settings.VERSION}.",
            next_action=f"Instala Cauce {manifest['version']} o una versión posterior para abrirla.",
            missing=len(newer),
        )
    if _hash(root / manifest["database"]) != manifest["database_sha256"]:
        raise DomainError("bad_backup", "La base de datos de la copia no coincide con su registro.")
    present = (
        {str(f.relative_to(root / "files")): _hash(f) for f in (root / "files").rglob("*") if f.is_file()}
        if (root / "files").exists()
        else {}
    )
    if present != manifest["files"]:
        raise DomainError("bad_backup", "Faltan archivos adjuntos en la copia o están cambiados.")
    if manifest["engine"] == "sqlite":
        facts = _sqlite_facts(root / manifest["database"])
        if facts != manifest["facts"]:
            raise DomainError("bad_backup", "Los conteos o saldos de la copia no coinciden.")
        if facts["debit"] != facts["credit"]:
            raise DomainError("bad_backup", "Los libros de la copia no cuadran.")
    return manifest


def _known_migrations():
    return {f"{a}.{n}" for a, n in MigrationLoader(connection).disk_migrations} | set(migrations())


def verify(source: Path, password: str) -> dict:
    with tempfile.TemporaryDirectory(dir=settings.DATA_DIR / "tmp") as tmp:
        m = _open(Path(source), password, Path(tmp))
        return {k: m[k] for k in ("version", "created", "engine", "facts", "note")} | {"attachments": len(m["files"])}


def restore(source: Path, password: str) -> dict:
    """Check everything first, add the attachments, then swap the database in one step. Any failure changes nothing."""
    before = None
    if _has_companies():
        if not _is_sqlite():
            raise Conflict(
                "server_restore",
                "Un servidor solo restaura sobre una base vacía.",
                next_action="Sigue docs/recuperacion.md",
            )
        before = create(password, note="Antes de restaurar")
    with tempfile.TemporaryDirectory(dir=settings.DATA_DIR / "tmp") as tmp:
        manifest = _open(Path(source), password, Path(tmp))
        if manifest["engine"] != connection.vendor:
            raise DomainError("other_engine", "Esta copia es de otro tipo de instalación. Sigue docs/recuperacion.md")
        root = Path(tmp) / "content"
        # Stored files never change and have unique names, so adding them cannot damage what is already there.
        for name in manifest["files"]:
            target = settings.FILES_DIR / name
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / "files" / name, target)
        connections.close_all()
        _load_database(root / manifest["database"])
    from django.core.management import call_command

    call_command("migrate", verbosity=0, interactive=False)
    _save_state({**_state(), "paused": True, "restored": timezone.now().isoformat()})
    return {"facts": manifest["facts"], "safety_copy": before and before["path"]}


def _load_database(path: Path):
    if _is_sqlite():
        # The engine's own copy: atomic, and safe with other connections open.
        source, live = sqlite3.connect(path), sqlite3.connect(str(settings.DATABASES["default"]["NAME"]), timeout=20)
        source.backup(live)
        source.close()
        live.close()
        return
    _postgres(
        "pg_restore", "--clean", "--if-exists", "--no-owner", "--single-transaction", "--exit-on-error", str(path)
    )


def _postgres(program, *args):
    db = settings.DATABASES["default"]
    where = ["-h", db["HOST"], "-p", str(db["PORT"]), "-U", db["USER"], "-d", db["NAME"]]
    env = {**os.environ, "PGPASSWORD": db["PASSWORD"]}
    subprocess.run([program, *where, *args], check=True, env=env)  # noqa: S603 - fixed programs, server settings


def _has_companies():
    from core.models import Organization

    return Organization.objects.exists()


def listing():
    return [{**r, "exists": Path(r["path"]).exists()} for r in reversed(_state()["copies"])]
