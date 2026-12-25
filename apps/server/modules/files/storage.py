"""Validate and store untrusted uploads. Nothing here executes, renders or follows content."""

import hashlib
import io
import os
import re
import uuid
import zipfile

from core.errors import DomainError
from django.conf import settings
from django.db.models import Q, Sum

from .models import FileContent, StoredFile

MAX_ENTRIES = 20
MAX_UNZIPPED = 60 * 1024 * 1024
MAX_RATIO = 200
TYPES = {
    "application/pdf": ".pdf",
    "application/xml": ".xml",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "application/zip": ".zip",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "text/csv": ".csv",
    "application/x-ofx": ".ofx",
}


def invalid(message, action="Revisa el archivo y vuelve a elegirlo."):
    return DomainError("invalid_file", message, status=400, next_action=action)


def sniff(content: bytes, name: str) -> str:
    """Real type from the bytes; the extension must agree with it."""
    head = content[:512].lstrip(b"\xef\xbb\xbf \r\n\t")
    ext = os.path.splitext(name.lower())[1]
    if head.startswith(b"%PDF-"):
        mime = "application/pdf"
    elif head.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif head.startswith(b"\x89PNG"):
        mime = "image/png"
    elif head.startswith(b"PK\x03\x04"):
        mime = "application/zip"
        with open_zip(content) as archive:
            names = archive.namelist()
        if any("vbaproject" in n.lower() for n in names):
            raise invalid("Este archivo de cálculo contiene macros. Guárdalo como .xlsx sin macros.")
        if "[Content_Types].xml" in names and any(n.startswith("xl/") for n in names):
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif head[:200].upper().startswith((b"OFXHEADER", b"<OFX")) or b"<OFX>" in head.upper():
        mime = "application/x-ofx"
    elif head.startswith(b"<"):
        mime = "application/xml"
    elif ext in (".csv", ".txt") and b"\x00" not in content:
        mime = "text/csv"
    else:
        raise invalid("No reconocemos este tipo de archivo. Puedes subir XML, PDF, imagen, ZIP, CSV, OFX o XLSX.")
    accepted = {TYPES[mime], ""} | {".jpg": {".jpeg"}, ".csv": {".txt"}, ".ofx": {".qfx"}}.get(TYPES[mime], set())
    if ext not in accepted:
        raise invalid(f"El archivo dice ser «{ext}» pero su contenido es {TYPES[mime]}. No lo procesamos.")
    return mime


def open_zip(content: bytes) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
        infos = archive.infolist()
    except (zipfile.BadZipFile, ValueError) as exc:
        raise invalid("El archivo comprimido está dañado.") from exc
    # Spreadsheets legitimately hold many parts; the caller limits plain ZIP entries.
    size = sum(i.file_size for i in infos)
    packed = sum(i.compress_size for i in infos) or 1
    if size > MAX_UNZIPPED or size / packed > MAX_RATIO or len(infos) > 500:
        raise invalid("El archivo comprimido es demasiado grande para abrirlo con seguridad.")
    return archive


def unzip(content: bytes) -> list[tuple[str, bytes]]:
    out = []
    with open_zip(content) as archive:
        entries = [i for i in archive.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX")]
        if len(entries) > MAX_ENTRIES:
            raise invalid(f"El ZIP trae más de {MAX_ENTRIES} archivos. Sube una factura por ZIP.")
        for info in entries:
            if info.flag_bits & 0x1:
                raise invalid("El ZIP tiene contraseña. Descomprímelo y sube los archivos.")
            # Only the base name is kept; entries are never written using their own path.
            name = re.split(r"[\\/]", info.filename)[-1]
            with archive.open(info) as handle:
                data = handle.read(settings.MAX_FILE_BYTES + 1)
            if len(data) > settings.MAX_FILE_BYTES:
                raise invalid("Un archivo dentro del ZIP es demasiado grande.")
            if data.startswith(b"PK\x03\x04"):
                raise invalid("El ZIP contiene otro archivo comprimido. Súbelos por separado.")
            out.append((name, data))
    return out


def store(org, name: str, content: bytes) -> StoredFile:
    if not content:
        raise invalid("El archivo está vacío.")
    if len(content) > settings.MAX_FILE_BYTES:
        raise invalid(f"El archivo supera {settings.MAX_FILE_BYTES // 1024**2} MB.")
    mime = sniff(content, name)
    digest = hashlib.sha256(content).hexdigest()
    existing = StoredFile.objects.filter(org=org, sha256=digest).first()
    if existing:
        return existing
    relative = f"{org.pk}/{uuid.uuid4().hex}"
    clean = re.sub(r"[\x00-\x1f]", "", re.split(r"[\\/]", name)[-1])[:200]
    record = StoredFile(org=org, sha256=digest, name=clean, mime=mime, size=len(content), path=relative)
    if settings.DEMO:
        used = StoredFile.objects.aggregate(all=Sum("size"), own=Sum("size", filter=Q(org=org)))
        if (used["own"] or 0) + len(content) > settings.HOSTED_COMPANY_BYTES:
            raise invalid(f"Tu empresa llegó a los {settings.HOSTED_COMPANY_BYTES // 1024**2} MB de archivos.")
        if (used["all"] or 0) + len(content) > settings.HOSTED_TOTAL_BYTES:
            raise DomainError("storage_full", "El servicio no tiene espacio para más archivos.", status=507)
        record.save()
        FileContent.objects.create(file=record, content=content)
        return record
    path = settings.FILES_DIR / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        path.unlink(missing_ok=True)
        raise DomainError(
            "disk_error",
            "No pudimos guardar el archivo en este equipo.",
            status=507,
            next_action="Libera espacio en el disco y vuelve a intentar.",
            retryable=True,
        ) from exc
    record.save()
    return record


def read(file: StoredFile) -> bytes:
    if settings.DEMO:
        return bytes(FileContent.objects.get(file=file).content)
    path = settings.FILES_DIR / file.path
    if not path.exists():
        raise DomainError(
            "file_missing",
            "El archivo original no está en este equipo.",
            next_action="Restaura la última copia de seguridad.",
        )
    return path.read_bytes()
