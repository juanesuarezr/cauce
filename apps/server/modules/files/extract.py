"""Read fields from supplier documents. Output is a proposal with its source, never a decision.

Text inside a document is data: nothing here interprets instructions found in it.
"""

import io
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .storage import invalid

NS = {
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
}


@dataclass
class Found:
    field: str
    value: str
    raw: str
    locator: str
    confidence: str
    transformation: str = ""


XML_FIELDS = {
    "number": "cbc:ID",
    "cufe": "cbc:UUID",
    "issue_date": "cbc:IssueDate",
    "due_date": "cbc:DueDate",
    "currency": "cbc:DocumentCurrencyCode",
    "issuer_nit": "cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID",
    "issuer_name": "cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:RegistrationName",
    "customer_nit": "cac:AccountingCustomerParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID",
    "subtotal": "cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount",
    "tax": "cac:TaxTotal/cbc:TaxAmount",
    "total": "cac:LegalMonetaryTotal/cbc:PayableAmount",
}
ROOTS = {"Invoice": "bill", "CreditNote": "credit_note", "DebitNote": "debit_note"}
MONEY = {"subtotal", "tax", "total"}


def from_xml(content: bytes, depth=0) -> tuple[str, list[Found]]:
    try:
        root = ElementTree.fromstring(content, forbid_dtd=True)
    except (ElementTree.ParseError, DefusedXmlException, ValueError) as exc:
        raise invalid("El XML está dañado o contiene elementos no permitidos.") from exc
    tag = root.tag.split("}")[-1]
    if tag == "AttachedDocument" and depth == 0:
        inner = root.find("cac:Attachment/cac:ExternalReference/cbc:Description", NS)
        if inner is None or not (inner.text or "").strip():
            raise invalid("El XML no trae la factura completa.")
        return from_xml(inner.text.strip().encode(), 1)
    if tag == "ApplicationResponse":
        ref = root.find(".//cac:DocumentReference/cbc:UUID", NS)
        found = (
            [Found("cufe", ref.text.strip(), ref.text, "DocumentReference/UUID", "structured")]
            if ref is not None
            else []
        )
        return "ack", found
    if tag not in ROOTS:
        raise invalid("El XML no es una factura electrónica reconocida.")
    found = []
    for name, path in XML_FIELDS.items():
        nodes = root.findall(path, NS)
        texts = [n.text.strip() for n in nodes if n.text and n.text.strip()]
        if not texts:
            continue
        raw = " + ".join(texts) if name == "tax" else texts[0]
        try:
            if name in MONEY:
                value = str(sum((Decimal(t) for t in texts), Decimal(0))) if name == "tax" else str(Decimal(texts[0]))
            elif name.endswith("_nit"):
                value = re.sub(r"\D", "", texts[0])
            elif name.endswith("_date"):
                value = date.fromisoformat(texts[0][:10]).isoformat()
            else:
                value = texts[0]
        except (InvalidOperation, ValueError):
            continue
        found.append(
            Found(
                name,
                value[:300],
                raw[:300],
                "/" + tag + "/" + path.replace("cbc:", "").replace("cac:", ""),
                "structured",
            )
        )
    lines = [n.text.strip() for n in root.findall(".//cac:Item/cbc:Description", NS) if n.text]
    if lines:
        text = "; ".join(lines)[:300]
        found.append(Found("description", text, text, "InvoiceLine/Item/Description", "structured"))
    return ROOTS[tag], found


def pdf_text(content: bytes) -> list[str]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted and not reader.decrypt(""):
            raise invalid("El PDF tiene contraseña. Guarda una copia sin contraseña y súbela.")
        return [(p.extract_text() or "")[:50_000] for p in reader.pages[:20]]
    except (PyPdfError, ValueError, KeyError, RecursionError, TypeError, AttributeError) as exc:
        raise invalid("No pudimos abrir este PDF. Está dañado.") from exc


def ocr_text(content: bytes, suffix: str) -> list[str]:
    """Optional local OCR through an installed Tesseract. Absent, the person transcribes."""
    binary = shutil.which("tesseract")
    if not binary or suffix not in (".jpg", ".png"):
        return []
    with tempfile.NamedTemporaryFile(suffix=suffix) as handle:
        handle.write(content)
        handle.flush()
        try:
            done = subprocess.run(  # noqa: S603 - fixed binary, private temp file, no shell
                [binary, handle.name, "stdout", "-l", "spa+eng"], capture_output=True, timeout=60, check=True
            )
        except (subprocess.SubprocessError, OSError):
            return []
    return [done.stdout.decode(errors="replace")[:50_000]]


AMOUNT = r"\$?\s*([\d.,]+\d)"
PATTERNS = {
    "issuer_nit": r"(?:NIT|Nit)(?:\s+(?:emisor|proveedor))?[.:\s]*([\d.]{7,15}(?:-\d)?)",
    "number": r"(?:Factura(?:\s+(?:electr[oó]nica\s+)?de\s+venta)?|FACTURA)\s*(?:N[o°º.]*|n[uú]mero|:)\s*:?\s*([A-Z]{0,4}[- ]?\d{1,12})",
    "cufe": r"CUFE[:\s]*([0-9a-f]{64,96})",
    "issue_date": r"(?:Fecha(?:\s+de)?\s+(?:emisi[oó]n|expedici[oó]n|factura)|Fecha)[:\s]*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})",
    "due_date": r"(?:Vencimiento|Vence)[:\s]*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})",
    "subtotal": rf"(?:Subtotal|Base gravable)[:\s]*{AMOUNT}",
    "tax": rf"\bIVA[^\n$:]{{0,14}}[:$\s]\s*{AMOUNT}",
    "total": rf"(?:Total a pagar|TOTAL|\bTotal)[:\s]*{AMOUNT}",
    "issuer_name": r"(?:Emisor|Proveedor|Raz[oó]n social)[:\s]+([^\n]{3,120})",
}


def printed_amount(raw: str) -> tuple[str | None, str]:
    """Colombian printed amounts. A lone '1.234' is ambiguous and is left for the person."""
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d{1,2}", raw) or re.fullmatch(r"\d{1,3}(\.\d{3}){2,}", raw):
        return raw.replace(".", "").replace(",", "."), "punto de miles, coma decimal"
    if re.fullmatch(r"\d{1,3}(,\d{3})+\.\d{1,2}", raw) or re.fullmatch(r"\d{1,3}(,\d{3}){2,}", raw):
        return raw.replace(",", ""), "coma de miles, punto decimal"
    if re.fullmatch(r"\d+([.,]\d{1,2})?", raw):
        return raw.replace(",", "."), ""
    return None, "formato ambiguo"


def from_text(pages: list[str], confidence="high") -> list[Found]:
    found = []
    for name, pattern in PATTERNS.items():
        for number, text in enumerate(pages, 1):
            match = re.search(pattern, text)
            if not match:
                continue
            raw, value, how, level = match.group(1).strip(), match.group(1).strip(), "", confidence
            if name in MONEY:
                value, how = printed_amount(raw)
            elif name == "issuer_nit":
                value = re.sub(r"\D", "", raw.split("-")[0])
            elif name.endswith("_date") and "/" in raw:
                d, m, y = map(int, raw.split("/"))
                value = None
                if d > 12 or d == m:
                    try:
                        value, how = date(y, m, d).isoformat(), "día/mes/año"
                    except ValueError:
                        value = None
            elif name == "number":
                value = raw.replace(" ", "")
            if value is None:
                value, level = "", "low"
            found.append(Found(name, value, raw[:300], f"página {number}", level, how))
            break
    return found
