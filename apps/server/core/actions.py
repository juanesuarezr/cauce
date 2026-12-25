"""What each command looks like for a person: labels, when it makes sense and what will happen.

This is only presentation. Every rule is checked again by the command itself.
"""

from rest_framework import serializers

from core.api import COMMANDS, RESOURCES, ExactDecimal, Money, OrgKey

LABELS = {
    "account": "Cuenta contable", "accrual": "Causación previa que reemplaza", "active": "Activa", "amount": "Valor",
    "authorized_by": "Quién autorizó la entrega", "bank_account": "Cuenta de banco", "bank_line": "Movimiento del extracto",
    "basis": "Base del reparto", "basis_version": "Versión de la base", "beneficiary": "Cuenta de quien recibe",
    "bill": "Gasto", "bills": "Gastos", "campaign": "Campaña", "capability": "Alcance", "category": "Tipo de costo",
    "channel": "Por dónde se envió", "closing": "Saldo final del extracto", "code": "Código", "codes": "Códigos de las muestras",
    "concept": "Concepto", "contract_number": "Número del contrato", "cost_center": "Centro de costo", "credit": "Crédito",
    "cufe": "CUFE (código único de la factura electrónica)", "date": "Fecha", "date_format": "Formato de las fechas",
    "debit": "Débito", "decision": "Decisión", "description": "Descripción", "dispute": "Motivo de la discusión",
    "due_date": "Fecha de vencimiento", "employee": "Persona", "end": "Fecha final", "evidence": "Soporte de la decisión",
    "exception": "Qué pasó con la muestra", "expires": "Fecha de vencimiento", "include": "Filas a importar",
    "installment": "Cuota", "in_purchase_unit": "La cantidad está en la unidad de compra", "invoice": "Factura de venta",
    "issue_date": "Fecha de la factura", "issuer_name": "Quién la emitió", "issuer_nit": "NIT de quien la emitió",
    "item": "Artículo", "kind": "Tipo", "lines": "Líneas", "loan": "Crédito", "lot": "Lote", "memo": "Descripción",
    "month": "Mes", "municipality": "Municipio", "name": "Nombre", "no_order_reason": "Motivo para no usar orden de compra",
    "note": "Nota", "number": "Número", "number_format": "Formato de los números", "opening": "Saldo inicial del extracto",
    "order": "Orden", "other": "La otra parte del traslado", "paid": "Valor pagado", "party": "Tercero", "payment": "Pago",
    "point": "Punto de muestreo", "project": "Proyecto", "promise_date": "Fecha en que prometió pagar",
    "proof": "Constancia de entrega", "quantity": "Cantidad", "rate": "Tarifa", "reason": "Motivo",
    "receipt": "Número del comprobante", "received_by": "Quién recibió", "reference": "Número o referencia",
    "rule": "Regla que se aplica", "sheet": "Hoja del archivo", "source_id": "Anticipo", "source_key": "Referencia del costo",
    "start": "Fecha inicial", "state": "Estado", "status": "Estado", "step": "Etapa", "submit": "Enviar a revisión",
    "subtotal": "Valor antes de impuestos", "supplier": "Proveedor", "support": "Soporte", "targets": "Entre quiénes se reparte",
    "tax": "IVA", "total": "Total", "unit_cost": "Costo por unidad", "unit_price": "Valor unitario", "units": "Conceptos a cobrar",
    "valid_to": "Vigente hasta", "vat": "IVA", "vat_basis": "Sustento del IVA", "vat_deductible": "El IVA se puede descontar",
    "vat_rate": "Tarifa de IVA (0,19 para el 19 %)", "warehouse": "Almacén", "weight": "Peso en el reparto", "withholding": "Retención",
    "withholding_support": "Sustento de la retención", "year": "Año",
}  # fmt: skip

CHOICES = {
    "ok": "Disponible", "review": "En revisión", "dmy": "Día/mes/año", "mdy": "Mes/día/año", "comma": "1.234,56", "dot": "1,234.56",
    "receipt_ack": "Acuse de recibo de la factura", "goods_ack": "Recibo del bien o servicio", "claim": "Reclamo", "accepted": "Aceptada",
    "tax.withholding_services": "Retención en la fuente por servicios", "tax.vat_services": "IVA de servicios",
    "delivered": "Entregada al cliente", "filed": "Radicada", "returned": "Devuelta por el cliente", "contingency": "Contingencia",
    "assignment": "Cesión de la factura", "contact": "Contacto con el cliente", "reminder": "Recordatorio",
    "cash": "Dinero en el banco", "advance": "Anticipo", "income_withholding": "Retención en la fuente",
    "vat_withholding": "Retención de IVA", "municipal_withholding": "Retención de ICA", "contract_guarantee": "Retención en garantía",
    "stamp": "Estampilla", "other": "Otro", "fee": "Comisión del banco", "gmf": "Cuatro por mil", "interest_paid": "Intereses pagados",
    "interest_income": "Intereses recibidos", "transit": "En tránsito", "unidentified": "Todavía no sé qué es", "tax": "Pago de impuestos",
    "contributions": "Pago de seguridad social", "capital": "Aporte de capital", "refund": "Reintegro", "own": "Lo hacemos nosotros",
    "outsourced": "Lo hace un tercero", "no": "No está cubierto", "rejected": "Rechazada", "missing": "No llegó",
    "repeat_us": "Repetir y lo asume la empresa", "repeat_client": "Repetir y lo paga el cliente", "cancel": "Cancelar la muestra",
    "absorb": "Lo asume la empresa", "charge": "Lo paga el cliente", "field": "Campo", "staff": "Personal", "supplies": "Insumos",
    "third": "Terceros", "quality": "Control de calidad", "equipment": "Equipos", "indirect": "Costos indirectos",
    "documents": "Documentos completos", "banks": "Bancos conciliados", "projects": "Proyectos revisados",
    "payroll_taxes": "Nómina e impuestos", "adjustments": "Ajustes", "reports": "Informes revisados", "approve": "Aprobación",
    "pila": "Planilla PILA", "electronic": "Nómina electrónica", "active": "En ejecución", "finished": "Terminado", "settled": "Liquidado",
}  # fmt: skip

# path -> (when it applies, what happens, needs attention). `when` compares fields of the record already on screen.
DRAFT_OR_RETURNED = {"status": "draft returned"}
OPEN_INVOICE = {"prep_status": "draft ready"}
SHOW: dict[str, tuple[dict, str]] = {
    "documents/{id}/not-duplicate": ({"status": "compare"}, "Se conservan las dos facturas y esta sigue a revisión."),
    "documents/{id}/discard": ({"status": "review conflict compare"}, "El archivo original se conserva. No se crea ningún gasto."),
    "imports/{id}/commit": ({"status": "preview"}, "Se guardan solo las filas válidas que revisaste."),
    "imports/{id}/revert": ({"status": "committed"}, "Se retiran las filas de este lote que nadie ha usado."),
    "bills/{id}/submit": (DRAFT_OR_RETURNED, "Pasa a contabilidad. Todavía no crea una deuda ni un pago."),
    "bills/{id}/post": ({"status": "review"}, "Se crea la cuenta por pagar y su asiento. No se paga nada."),
    "bills/{id}/return": ({"status": "review"}, "Vuelve a quien lo registró, con tu motivo."),
    "bills/{id}/reverse": ({"status": "posted"}, "Se crea un asiento contrario con fecha de hoy. El original se conserva."),
    "bills/{id}/event": ({"status": "posted"}, "Solo se anota aquí. El evento debe hacerse antes en el canal oficial."),
    "bills/{id}/withholding": ({"status": "draft returned review"}, "Se calcula con la regla vigente en la fecha de la factura."),
    "invoices/{id}/vat": (OPEN_INVOICE, "Cambia el total de este borrador."),
    "invoices/{id}/prepare": (OPEN_INVOICE, "Se comprueba que no falte nada. Todavía no se emite."),
    "invoices/{id}/register-issued": ({"prep_status": "ready"}, "Se contabiliza la venta con el número oficial que escribas."),
    "invoices/{id}/discard": (OPEN_INVOICE, "El borrador deja de contar. Se conserva su historial."),
    "invoices/{id}/event": ({"prep_status": "issued"}, "Se anota en la historia de la factura. No se envía ningún mensaje."),
    "invoices/{id}/impair": ({"posted": True}, "Se registra una pérdida estimada. El cliente sigue debiendo lo mismo."),
    "notes/{id}/post": ({"posted": False}, "Cambia el saldo de la factura y crea su asiento."),
    "advances/{id}/post": ({"posted": False}, "Se registra como un saldo por usar, no como una venta."),
    "advances/{id}/apply": ({"posted": True}, "Baja el saldo de la factura con dinero que ya había entrado o salido."),
    "advances/{id}/return": ({"posted": True}, "Se une con el movimiento del extracto que devuelve el dinero."),
    "deductions/{id}/release": ({"applied": True}, "La garantía devuelta deja de estar por cobrar."),
    "deductions/{id}/certificate": ({"certificate": False}, "Se anota que ya tienes el certificado."),
    "bank-lines/{id}/classify": ({"status": "open"}, "Se crea el asiento de este movimiento."),
    "bank-lines/{id}/transfer": ({"status": "open"}, "Se unen las dos partes. No cuenta como venta ni como gasto."),
    "bank-lines/{id}/undo": ({"status": "partial matched"}, "El extracto no cambia. La factura recupera su saldo."),
    "payments/{id}/change": ({"status": "prepared approved"}, "Se anulan las aprobaciones que ya tenía."),
    "payment-intents/{id}/approve": ({"status": "prepared"}, "Autorizas este valor, a esta cuenta. Aún no sale dinero."),
    "payments/{id}/mark-sent": ({"status": "approved"}, "Solo anota que ya hiciste el envío en el portal de tu banco."),
    "payments/{id}/confirm": ({"status": "sent unknown"}, "Baja lo que debes y crea el asiento."),
    "payments/{id}/returned": ({"status": "sent unknown confirmed reconciled"}, "La deuda vuelve a quedar abierta."),
    "payments/{id}/cancel": ({"status": "prepared approved"}, "El pago no se hará. La deuda sigue abierta."),
    "party-accounts/{id}/verify": ({"status": "pending"}, "Desde ahora se puede pagar a esta cuenta."),
    "expenses/{id}/submit": ({"status": "draft rejected"}, "Pasa a otra persona para su aprobación."),
    "expenses/{id}/approve": ({"status": "review"}, "Se registra el gasto y su asiento."),
    "expenses/{id}/reject": ({"status": "review"}, "Vuelve a quien lo registró, con tu motivo."),
    "lots/{id}/consume": ({"status": "ok"}, "Baja la existencia y suma el costo donde se usó."),
    "lots/{id}/reserve": ({"status": "ok"}, "Aparta la cantidad. No cambia el costo."),
    "lots/{id}/write-off": ({}, "Baja la existencia y se registra como pérdida."),
    "lots/{id}/move": ({"status": "ok"}, "La cantidad total no cambia."),
    "lots/{id}/status": ({}, "Un lote en revisión no se puede consumir."),
    "stock-moves/{id}/return": ({"kind": "out"}, "Vuelve al almacén con el mismo costo con que salió."),
    "stock-counts/{id}/approve": ({"status": "pending"}, "La existencia queda igual a lo contado."),
    "lab-quotes/{id}/approve": ({"status": "draft"}, "Esta versión queda fija y se puede abrir una orden con ella."),
    "lab-quotes/{id}/copy": ({"status": "approved draft"}, "Se crea otra versión. Esta no cambia."),
    "lab-orders/{id}/load-quote": ({"status": "open"}, "Se copian los conceptos aprobados por el cliente."),
    "lab-orders/{id}/samples": ({"status": "open field lab"}, "Cada código queda como una muestra por recibir."),
    "lab-orders/{id}/receive-all": ({"status": "open field lab"}, "Todas las muestras pendientes quedan aceptadas."),
    "lab/orders/{id}/invoice": ({"kind": "external related"}, "Se crea un borrador solo con lo que el cliente autorizó."),
    "lab/orders/{id}/allocate": ({"kind": "internal"}, "Este trabajo se incluirá en el costo del proyecto. No se creará otra venta."),
    "samples/{id}/receive": ({"status": "pending"}, "Se anota el estado que informó el técnico."),
    "samples/{id}/decide": ({"status": "rejected missing"}, "Define quién asume la repetición."),
    "occurrences/{id}/decide": ({"decision": "pending"}, "Repetir un ensayo cuesta dinero. Indica quién lo asume."),
    "reports-lab/{id}/release": ({"status": "draft"}, "Queda como versión entregada. La anterior se conserva."),
    "ledger/entries/{id}/reverse": ({}, "Se crea un asiento contrario. El original se conserva."),
    "periods/{id}/close": ({"status": "open"}, "Nadie podrá registrar con fechas de este mes. Se guarda una foto de los saldos."),
    "periods/{id}/reopen": ({"status": "closed"}, "Se podrá registrar de nuevo en el mes. Queda anotado quién y por qué."),
    "periods/{id}/step": ({"status": "open"}, "Marca la etapa como revisada por ti."),
    "payroll-events/{id}/approve": ({"approved": False}, "Entra en el cálculo de la nómina del mes."),
    "payroll-runs/{id}/simulate": ({"status": "draft simulated"}, "Es una simulación. Puedes repetirla."),
    "payroll-runs/{id}/approve": ({"status": "simulated"}, "Los valores quedan fijos. Los cambios serán ajustes."),
    "payroll-runs/{id}/post": ({"status": "approved"}, "Se crea el asiento de la nómina."),
    "payroll-runs/{id}/receipt": ({"status": "approved posted"}, "Solo anota el soporte del canal oficial."),
    "payroll-runs/{id}/adjust": ({"status": "posted"}, "Se crea una nómina de ajuste. La original no cambia."),
    "payslips/{id}/pay": ({}, "Prepara el pago. Otra persona debe aprobarlo."),
    "payslips/{id}/delivered": ({"delivered": False}, "Anota que la persona ya recibió su desprendible."),
    "offers/{id}/approve": ({"status": "draft"}, "Esta versión queda fija."),
    "offers/{id}/copy": ({}, "Se crea otra versión. Esta no cambia."),
    "offers/{id}/convert": ({"status": "approved"}, "Se crea el proyecto con su presupuesto."),
    "contract-changes/{id}/approve": ({"status": "draft"}, "Cambia el valor o las fechas vigentes del contrato."),
    "projects/{id}/status": ({}, "Cambia el estado del proyecto y queda anotado."),
    "claims/{id}/submit": ({"status": "draft rejected"}, "Pasa a otra persona para validar el avance."),
    "claims/{id}/approve": ({"status": "review"}, "Confirmas que el trabajo se hizo. Todavía no se cobra."),
    "claims/{id}/reject": ({"status": "review approved"}, "Vuelve a quien la preparó, con tu motivo."),
    "claims/{id}/accept": ({"status": "approved"}, "Anota que el cliente aceptó el acta."),
    "claims/{id}/invoice": ({"status": "approved accepted"}, "Se crea un borrador de factura con lo que se cobra y se descuenta."),
    "time-entries/{id}/approve": ({"approved": False}, "Las horas entran en el costo del proyecto."),
    "recognitions/{id}/post": ({"posted": False}, "Se registra el ingreso del periodo."),
    "venture-reports/{id}/post": ({"posted": False}, "Se registra solo la parte de tu empresa."),
    "rules/{id}/verify": ({"status": "unverified"}, "La empresa podrá usar esta regla. Queda tu nombre."),
    "rules/{id}/end": ({"status": "verified"}, "Los cálculos de fechas posteriores usarán otra versión."),
    "obligations/{id}/prepare": ({"status": "open prepared"}, "Se arma el papel de trabajo desde los libros. No se presenta nada."),
    "obligations/{id}/filed": ({"status": "prepared open"}, "Solo anota lo que ya presentaste en el canal oficial."),
    "obligations/{id}/not-applicable": ({"status": "open prepared"}, "Deja de aparecer como pendiente. Queda tu motivo."),
    "filings/{id}/review": ({"status": "draft"}, "Queda tu nombre como segunda revisión."),
    "corporate-acts/{id}/post": ({"posted": False}, "Crea el asiento de la decisión."),
    "automations/{id}/activate": ({"status": "draft paused"}, "Empieza a trabajar con los registros nuevos."),
    "automations/{id}/pause": ({"status": "active"}, "Deja de actuar. Los eventos quedan guardados."),
    "lab-quote-lines/{id}/scope": ({}, "Queda la decisión de calidad sobre este concepto."),
}  # fmt: skip

# These need a screen of their own; the generic form would hide what matters.
OWN_SCREEN = {
    "documents/{id}/review", "imports/{id}/options", "invoices/{id}/lines", "bank-lines/{id}/link", "claims/{id}/lines",
    "rules/{id}/simulate",
}  # fmt: skip


def describe_input(name, f):
    out = {
        "key": name,
        "label": str(f.label or ""),
        "required": f.required,
        "editable": True,
        "help": str(f.help_text or ""),
    }
    out["label"] = LABELS.get(name, out["label"])
    kind = "text"
    if isinstance(f, serializers.ListSerializer):
        kind = "rows"
        out["fields"] = [describe_input(n, x) for n, x in f.child.fields.items()]
    elif isinstance(f, OrgKey):
        kind = "ref"
        model = f.queryset.model
        out["resource"] = next((r.name for r in RESOURCES.values() if r.model is model), "")
    elif isinstance(f, serializers.ListField):
        kind = "list"
    elif isinstance(f, serializers.ChoiceField):
        kind = "choice"
        out["choices"] = [{"value": k, "label": CHOICES.get(k, v)} for k, v in f.choices.items()]
    else:
        for cls, k in (
            (Money, "money"),
            (ExactDecimal, "decimal"),
            (serializers.DateField, "date"),
            (serializers.BooleanField, "boolean"),
            (serializers.IntegerField, "integer"),
        ):
            if isinstance(f, cls):
                kind = k
                break
        if name in ("reason", "note", "evidence", "exception"):
            kind = "longtext"
    return out | {"type": kind}


def actions_for(caps) -> dict[str, list]:
    """Actions this person may take, by resource."""
    out: dict[str, list] = {}
    for path, c in COMMANDS.items():
        if not c["on"] or c["cap"] not in caps or path in OWN_SCREEN:
            continue
        when, effect = SHOW[path]
        body = c["body"]
        out.setdefault(c["on"], []).append(
            {
                "path": path,
                "label": c["summary"],
                "effect": effect,
                "when": when,
                "risky": c["risky"],
                "fields": [describe_input(n, f) for n, f in body().fields.items()] if body else [],
            }
        )
    return out
