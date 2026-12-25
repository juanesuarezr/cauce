"""Read CSV, XLSX and OFX without guessing. Ambiguous dates or amounts become questions."""

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .storage import invalid

DATE = re.compile(r"^\s*(\d{1,4})[/\-.](\d{1,2})[/\-.](\d{1,4})\s*$")
GROUPED = re.compile(r"^-?\d{1,3}(?:([.,])\d{3})+$")


def table(content: bytes, mime: str, options: dict) -> list[list[str]]:
    if mime.endswith("spreadsheetml.sheet"):
        return _xlsx(content, options)
    if mime == "application/x-ofx":
        return _ofx(content)
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    delimiter = options.get("delimiter")
    if not delimiter:
        head = text.splitlines()[0] if text.strip() else ""
        delimiter = max(";\t,|", key=head.count)
    rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(row)]
    if len(rows) > 20_001:
        raise invalid("El archivo tiene más de 20.000 filas. Divídelo por meses.")
    return rows


def sheets(content: bytes) -> list[str]:
    from openpyxl import load_workbook

    return load_workbook(io.BytesIO(content), read_only=True).sheetnames


def _xlsx(content, options):
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sheet = book[options["sheet"]] if options.get("sheet") else book.worksheets[0]
    except KeyError as exc:
        raise invalid("Esa hoja no existe en el archivo.") from exc
    except Exception as exc:
        raise invalid("No pudimos abrir la hoja de cálculo. Está dañada.") from exc
    rows = []
    for row in sheet.iter_rows(max_row=20_001, max_col=40, values_only=True):
        cells = [_cell(v) for v in row]
        if any(cells):
            rows.append(cells)
    return rows


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime | date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float):  # Spreadsheet numbers are binary; two decimals is their business meaning here.
        return format(Decimal(repr(value)).quantize(Decimal("0.01")), "f")
    if isinstance(value, int):
        return f"{value}.00" if abs(value) >= 1000 else str(value)
    return str(value).strip()


def _ofx(content):
    text = content.decode("utf-8", errors="replace")
    rows = [["fecha", "descripcion", "referencia", "id", "valor"]]

    def tag(name, block):
        m = re.search(rf"<{name}>([^<\r\n]*)", block, re.I)
        return m.group(1).strip() if m else ""

    for block in re.split(r"<STMTTRN>", text, flags=re.I)[1:]:
        d = tag("DTPOSTED", block)[:8]
        rows.append(
            [
                f"{d[:4]}-{d[4:6]}-{d[6:8]}",
                tag("NAME", block) or tag("MEMO", block),
                tag("CHECKNUM", block),
                tag("FITID", block),
                tag("TRNAMT", block),
            ]
        )
    if len(rows) == 1:
        raise invalid("El archivo OFX no trae movimientos.")
    return rows


def questions(dates: list[str], amounts: list[str], options: dict) -> list[dict]:
    """What the person must declare before importing."""
    out = []
    if not options.get("date_format") and (sample := _ambiguous_dates(dates)):
        out.append(
            {
                "field": "date_format",
                "sample": sample,
                "question": f"La fecha {sample} se puede leer de dos maneras. ¿Cuál es el orden?",
                "options": [["dmy", "Día / mes / año"], ["mdy", "Mes / día / año"]],
            }
        )
    if not options.get("number_format") and (sample := _ambiguous_amounts(amounts)):
        out.append(
            {
                "field": "number_format",
                "sample": sample,
                "question": f"El valor {sample} se puede leer de dos maneras. ¿Qué separa los decimales?",
                "options": [
                    ["comma", "La coma separa decimales (1.234 = mil doscientos treinta y cuatro)"],
                    ["dot", "El punto separa decimales (1,234 = mil doscientos treinta y cuatro)"],
                ],
            }
        )
    return out


def detect_date_format(values):
    seen = set()
    for v in values:
        m = DATE.match(v)
        if not m or len(m.group(1)) == 4:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        if a > 12:
            seen.add("dmy")
        elif b > 12:
            seen.add("mdy")
    return seen.pop() if len(seen) == 1 else None


def _ambiguous_dates(values):
    if detect_date_format(values):
        return None
    return next((v for v in values if (m := DATE.match(v)) and len(m.group(1)) != 4), None)


def detect_number_format(values):
    seen = set()
    for v in values:
        v = _bare(v)
        if "," in v and "." in v:
            seen.add("comma" if v.rfind(",") > v.rfind(".") else "dot")
        elif m := re.fullmatch(r"-?\d+([.,])\d{1,2}", v):
            seen.add("comma" if m.group(1) == "," else "dot")
        elif re.fullmatch(r"-?\d{1,3}(\.\d{3}){2,}", v):
            seen.add("comma")
        elif re.fullmatch(r"-?\d{1,3}(,\d{3}){2,}", v):
            seen.add("dot")
    return seen.pop() if len(seen) == 1 else None


def _ambiguous_amounts(values):
    if detect_number_format(values):
        return None
    return next((v for v in values if GROUPED.match(_bare(v))), None)


def _bare(v):
    return re.sub(r"[\s$]|COP", "", v)


def parse_date(value: str, fmt: str | None) -> date:
    m = DATE.match(value)
    if not m:
        raise ValueError("fecha no reconocida")
    a, b, c = (int(x) for x in m.groups())
    if len(m.group(1)) == 4:
        return date(a, b, c)
    if fmt not in ("dmy", "mdy"):
        raise ValueError("falta elegir el orden de la fecha")
    year = c if c > 99 else 2000 + c
    return date(year, b, a) if fmt == "dmy" else date(year, a, b)


def parse_amount(value: str, fmt: str | None) -> Decimal:
    v = _bare(value)
    negative = v.startswith("(") and v.endswith(")") or v.endswith("-")
    v = v.strip("()").rstrip("-")
    if "," in v or "." in v:
        if fmt == "comma":
            v = v.replace(".", "").replace(",", ".")
        elif fmt == "dot":
            v = v.replace(",", "")
        elif GROUPED.match(v):
            raise ValueError("falta elegir el separador decimal")
    try:
        out = Decimal(v)
    except InvalidOperation as exc:
        raise ValueError("valor no reconocido") from exc
    if out != out.quantize(Decimal("0.01")):
        raise ValueError("el valor tiene más de dos decimales")
    return -out if negative else out
